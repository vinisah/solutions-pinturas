"""Cadastro de obras com validação, vínculos e edição concorrente protegida."""
import json
from decimal import Decimal
from brasil import parse_numero, agora_br
from exceptions import ValidationError, CampoObrigatorioError
from validacao import normalizar_datas
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao

COLUNAS = ('nome', 'cliente', 'endereco', 'status', 'data_inicio', 'data_fim',
           'valor', 'equipe', 'observacoes', 'cliente_id', 'equipe_id')
STATUS = ('Orçamento', 'Em Andamento', 'Concluída', 'Cancelada')


def ensure_schema(conn, add_column):
    add_column(conn, 'obras', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS obras_incrementar_versao
        AFTER UPDATE OF nome,cliente,endereco,status,data_inicio,data_fim,valor,equipe,observacoes,cliente_id,equipe_id
        ON obras WHEN NEW.versao=OLD.versao
        BEGIN UPDATE obras SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    conn.execute('''CREATE TABLE IF NOT EXISTS obra_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, obra_id INTEGER NOT NULL,
        usuario TEXT NOT NULL, criado_em TEXT NOT NULL, acao TEXT NOT NULL,
        antes_json TEXT NOT NULL, depois_json TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_obra_eventos_obra ON obra_eventos(obra_id,id)')


def consultar_eventos(conn, obra_id=None, antes=None):
    filtros, valores = [], []
    for valor, coluna in [(obra_id, 'obra_id'), (antes, 'id')]:
        if valor is None:
            continue
        texto = str(valor).strip()
        if (not texto.isascii() or not texto.isdecimal() or len(texto) > 19
                or not 0 < int(texto) <= 9223372036854775807):
            raise ValidationError('Filtro de histórico inválido. Reabra a consulta.')
        filtros.append(coluna + ('<?' if coluna == 'id' else '=?'))
        valores.append(int(texto))
    sql = 'SELECT * FROM obra_eventos'
    if filtros:
        sql += ' WHERE ' + ' AND '.join(filtros)
    rows = conn.execute(sql + ' ORDER BY id DESC LIMIT 51', valores).fetchall()
    eventos = []
    for row in rows[:50]:
        evento = dict(row)
        evento['antes'] = json.loads(evento.pop('antes_json'))
        evento['depois'] = json.loads(evento.pop('depois_json'))
        eventos.append(evento)
    return eventos, len(rows) > 50


def _normalizar(dados):
    d = normalizar_datas('obras', dados)
    for campo, limite in [('nome', 200), ('cliente', 200), ('endereco', 500), ('equipe', 500), ('observacoes', 3000)]:
        d[campo] = str(d.get(campo) or '').strip()
        if len(d[campo]) > limite:
            raise ValidationError(f'{campo.capitalize()}: use até {limite} caracteres.')
    if not d['nome']:
        raise CampoObrigatorioError('nome')
    if not d['cliente']:
        raise ValidationError('Informe o nome do cliente da obra.')
    d['status'] = d.get('status', 'Orçamento')
    if d['status'] not in STATUS:
        raise ValidationError('Selecione uma situação válida para a obra.')
    try:
        d['valor'] = parse_numero(d.get('valor') if d.get('valor') not in (None, '') else 0)
    except ValueError as e:
        raise ValidationError(f'Valor da obra: {e}') from None
    if d['valor'] < 0:
        raise ValidationError('O valor da obra não pode ser negativo.')
    if Decimal(str(d['valor'])).as_tuple().exponent < -2:
        raise ValidationError('Informe o valor da obra com até duas casas decimais, por exemplo 1.234,56.')
    for campo in ('cliente_id', 'equipe_id'):
        bruto = str(d.get(campo) or '').strip()
        if bruto and (not bruto.isascii() or not bruto.isdecimal() or len(bruto) > 19 or not 0 < int(bruto) <= 9223372036854775807):
            raise ValidationError('Selecione um cliente ou equipe válido no cadastro.')
        d[campo] = int(bruto) if bruto else None
    return {campo: d.get(campo, '') for campo in COLUNAS}


def _vinculos(conn, dados, anterior=None):
    for campo, tabela, nome in [('cliente_id','clientes','cliente'), ('equipe_id','equipes','equipe')]:
        id_ = dados.get(campo)
        if not id_:
            continue
        row = conn.execute(f'SELECT ativo FROM {tabela} WHERE id=?', (id_,)).fetchone()
        if not row:
            raise ValidationError(f'O cadastro de {nome} selecionado não existe. Confira o vínculo.')
        if not row['ativo'] and (not anterior or anterior.get(campo) != id_):
            raise ValidationError(f'O cadastro de {nome} selecionado está inativo. Escolha um cadastro ativo.')


def _evento(conn, id_, quem, acao, antes):
    row = conn.execute('SELECT * FROM obras WHERE id=?', (id_,)).fetchone()
    depois = dict(row) if row else {}
    conn.execute('''INSERT INTO obra_eventos (obra_id,usuario,criado_em,acao,antes_json,depois_json)
        VALUES (?,?,?,?,?,?)''', (id_, quem, agora_br().isoformat(timespec='seconds'), acao,
                               json.dumps(antes, ensure_ascii=False), json.dumps(depois, ensure_ascii=False)))


def criar(conn, dados, *, chave=None, quem=''):
    dados = _normalizar(dados)
    payload = ['cadastro_obra', dados]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        _vinculos(conn, dados)
        campos = ','.join(COLUNAS)
        parametros = ','.join('?' for _ in COLUNAS)
        id_ = conn.execute(f'INSERT INTO obras ({campos}) VALUES ({parametros})', [dados[c] for c in COLUNAS]).lastrowid
        _evento(conn, id_, quem, 'Cadastro', {})
        confirmar_operacao(conn, chave, payload, {'id': id_})
        return id_


def editar(conn, id_, dados, *, versao=None, quem=''):
    with transacao(conn):
        row = conn.execute('SELECT * FROM obras WHERE id=?', (id_,)).fetchone()
        if not row:
            raise ValidationError('Obra não encontrada. Atualize a lista.')
        antes = dict(row)
        conferir_versao(antes['versao'], versao)
        novos = _normalizar({**antes, **dados})
        _vinculos(conn, novos, antes)
        campos = ','.join(c+'=?' for c in COLUNAS)
        conn.execute(f'UPDATE obras SET {campos} WHERE id=?', [novos[c] for c in COLUNAS] + [id_])
        _evento(conn, id_, quem, 'Edição', antes)


def excluir(conn, id_, quem=''):
    import database as db
    with transacao(conn):
        antes = db.get_obra(conn, id_)
        if not antes:
            raise ValidationError('Obra não encontrada. Atualize a lista.')
        for tabela, descricao in [('estoque_movimentos','movimentações de materiais'),
                                  ('diarios','diários registrados'), ('pedidos','pedidos vinculados'),
                                  ('kit_retiradas','retiradas de kits vinculadas')]:
            if conn.execute(f'SELECT 1 FROM {tabela} WHERE obra_id=? LIMIT 1', (id_,)).fetchone():
                raise ValidationError(f'Esta obra possui {descricao} e deve permanecer no histórico. Conclua ou cancele o cadastro em vez de excluir.')
        from services.vinculos_arquivados import possui_vinculo
        if possui_vinculo(conn,('diario',),'obra_id',id_):
            raise ValidationError('Esta obra possui diário na lixeira. Conclua ou cancele o cadastro para preservar a restauração.')
        snap = db._snapshot(conn, 'obras', 'id=?', (id_,), children=[('obra_setores','obra_id')])
        db.arquivar(conn, 'obra', id_, antes['nome'], snap, quem)
        from services.setores import registrar_evento as evento_setor
        for setor in conn.execute('SELECT * FROM obra_setores WHERE obra_id=?',(id_,)).fetchall():
            evento_setor(conn,setor,'Exclusão junto com a obra',quem)
        conn.execute('DELETE FROM obra_setores WHERE obra_id=?', (id_,))
        conn.execute('DELETE FROM obras WHERE id=?', (id_,))
        _evento(conn, id_, quem, 'Exclusão para lixeira', antes)


def restaurar_arquivo(conn, snapshot, quem=''):
    """Compõe a transação de restauração da lixeira, preservando IDs."""
    import database as db
    with transacao(conn, commit=False):
        if snapshot.get('_tabela') != 'obras':
            raise ValidationError('Arquivo de obra inválido. A restauração exige conferência.')
        pai = dict(snapshot['pai'])
        id_ = pai.get('id')
        if not isinstance(id_, int) or id_ < 1:
            raise ValidationError('Arquivo sem identificação válida da obra.')
        if conn.execute('SELECT 1 FROM obras WHERE id=?', (id_,)).fetchone():
            raise ValidationError('Já existe uma obra com a identificação original. Nenhum cadastro foi substituído.')
        _vinculos(conn, pai, pai)
        setores = snapshot.get('filhos', {}).get('obra_setores', [])
        for setor in setores:
            setor['versao'] = int(setor.get('versao',0))+1
            if setor.get('obra_id') != id_ or not setor.get('id'):
                raise ValidationError('O arquivo contém setor de outra obra ou sem identificação.')
            if conn.execute('SELECT 1 FROM obra_setores WHERE id=?', (setor['id'],)).fetchone():
                raise ValidationError('Já existe um setor com a identificação arquivada. Confira o conflito antes de restaurar.')
        pai['versao'] = int(pai.get('versao', 0)) + 1
        for tabela, registros in [('obras', [pai]), ('obra_setores', setores)]:
            for registro in registros:
                campos = ','.join(db._safe_ident(c) for c in registro)
                parametros = ','.join('?' for _ in registro)
                conn.execute(f'INSERT INTO {tabela} ({campos}) VALUES ({parametros})', list(registro.values()))
        from services.setores import registrar_evento as evento_setor
        for setor in setores:
            evento_setor(conn,setor,'Restauração junto com a obra',quem)
        _evento(conn, id_, quem, 'Restauração', {})
        return id_
