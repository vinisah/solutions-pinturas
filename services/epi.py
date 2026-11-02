"""Painel de EPI: entregas compostas e devoluções, sem reescrever saídas antigas."""
from collections import OrderedDict
from decimal import Decimal
import database as db
from brasil import agora_br
from exceptions import ValidationError
from .estoque import _item, _versao, numero, tipo_item, movimentar
from .transacoes import transacao, resultado_anterior, confirmar_operacao
from .apresentacao_epi import preparar_entrega
from .consulta_estoque import _normalizar

GRUPOS = ('Proteção das mãos', 'Proteção dos olhos', 'Proteção respiratória',
          'Proteção da cabeça', 'Proteção auditiva', 'Proteção dos pés',
          'Proteção do corpo', 'Proteção contra quedas')
MOTIVOS = ('Entrega inicial', 'Reposição por desgaste', 'Substituição por dano', 'Perda', 'Outra necessidade')


def ensure_schema(conn, add_column):
    add_column(conn, 'estoque', 'epi_grupo', "TEXT NOT NULL DEFAULT ''")
    conn.execute('''CREATE TRIGGER IF NOT EXISTS estoque_epi_incrementa_versao
        AFTER UPDATE OF epi_grupo ON estoque WHEN NEW.versao=OLD.versao
        BEGIN UPDATE estoque SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    statements = [
        '''CREATE TABLE IF NOT EXISTS epi_entregas (
            id INTEGER PRIMARY KEY AUTOINCREMENT, funcionario_id INTEGER NOT NULL,
            funcionario_nome TEXT NOT NULL, funcionario_funcao TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL, usuario TEXT NOT NULL, motivo TEXT NOT NULL,
            observacoes TEXT NOT NULL DEFAULT '')''',
        '''CREATE TABLE IF NOT EXISTS epi_entrega_itens (
            entrega_id INTEGER NOT NULL REFERENCES epi_entregas(id),
            movimento_id INTEGER PRIMARY KEY REFERENCES estoque_movimentos(id))''',
        '''CREATE TABLE IF NOT EXISTS epi_arquivos (
            id INTEGER PRIMARY KEY AUTOINCREMENT, estoque_id INTEGER, entrega_ref TEXT,
            tipo TEXT NOT NULL CHECK(tipo IN ('foto','comprovante')),
            arquivo TEXT NOT NULL UNIQUE, mime TEXT NOT NULL, sha256 TEXT NOT NULL,
            criado_em TEXT NOT NULL, usuario TEXT NOT NULL, motivo TEXT NOT NULL DEFAULT '',
            CHECK((tipo='foto' AND estoque_id IS NOT NULL AND entrega_ref IS NULL)
               OR (tipo='comprovante' AND estoque_id IS NULL AND entrega_ref IS NOT NULL)))''',
        '''CREATE TABLE IF NOT EXISTS epi_devolucoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, movimento_id INTEGER NOT NULL REFERENCES estoque_movimentos(id),
            quantidade REAL NOT NULL CHECK(quantidade>0), motivo TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'A conferir' CHECK(estado IN ('A conferir','Reintegrado','Descartado')),
            criado_em TEXT NOT NULL, usuario TEXT NOT NULL, avaliado_em TEXT,
            avaliador TEXT, parecer TEXT, entrada_id INTEGER REFERENCES estoque_movimentos(id))''',
        'CREATE INDEX IF NOT EXISTS idx_epi_entrega_itens ON epi_entrega_itens(entrega_id)',
        'CREATE INDEX IF NOT EXISTS idx_epi_arquivos_item ON epi_arquivos(estoque_id,id)',
        'CREATE INDEX IF NOT EXISTS idx_epi_arquivos_entrega ON epi_arquivos(entrega_ref,id)',
        'CREATE INDEX IF NOT EXISTS idx_epi_devolucoes_mov ON epi_devolucoes(movimento_id)',
    ]
    for sql in statements:
        conn.execute(sql)


def identificador(value):
    try:
        v = int(str(value))
        if not 0 < v <= 9223372036854775807:
            raise ValueError
        return v
    except (ValueError, TypeError):
        raise ValidationError('Identificador inválido. Reabra o formulário.') from None


def texto(value, label, maximum=500, minimum=0):
    value = str(value or '').strip()
    if not minimum <= len(value) <= maximum:
        raise ValidationError(f'{label}: use de {minimum} a {maximum} caracteres.')
    return value


def quantidade(value, unidade):
    n = numero(value, positivo=True)
    if _normalizar(unidade).strip() in ('un', 'unidade', 'unidades', 'par', 'pares', 'pacote', 'pacotes') and n != int(n):
        raise ValidationError('Informe uma quantidade inteira para unidades, pares ou pacotes.')
    return n


def conferir_itens(conn, funcionario_id, selecao, motivo, observacoes=''):
    fid = identificador(funcionario_id)
    if not db._funcionario_id_valida(conn, fid):
        raise ValidationError('Selecione um funcionário ativo para receber os EPIs.')
    if motivo not in MOTIVOS:
        raise ValidationError('Selecione o motivo da entrega.')
    observacoes = texto(observacoes, 'Observações', 1000, 5 if motivo == 'Outra necessidade' else 0)
    if not isinstance(selecao, list) or not 1 <= len(selecao) <= 100:
        raise ValidationError('Selecione de 1 a 100 EPIs para esta entrega.')
    vistos, itens = set(), []
    for dados in selecao:
        iid = identificador(dados.get('id'))
        if iid in vistos:
            raise ValidationError('O mesmo EPI aparece mais de uma vez. Reúna a quantidade em uma linha.')
        vistos.add(iid)
        item = _item(conn, iid)
        if tipo_item(item) != 'EPI':
            raise ValidationError('Esta entrega aceita somente itens classificados como EPI.')
        if not (item.get('ca') or '').strip():
            raise ValidationError(f"{item['produto']}: cadastre o CA antes de entregar.")
        if dados.get('versao') is None:
            raise ValidationError('Reabra a entrega para conferir o saldo atual.')
        _versao(item, dados['versao'])
        qtd = quantidade(dados.get('quantidade'), item['unidade'])
        if qtd > numero(item['quantidade']):
            raise ValidationError(f"{item['produto']}: estoque insuficiente.")
        itens.append({**item, 'entregar': qtd, 'saldo_depois': round(item['quantidade'] - qtd, 8)})
    return db.get_funcionario(conn, fid), itens, observacoes


def entregar(conn, funcionario_id, selecao, motivo, observacoes, usuario, *, chave):
    payload = ['epi_entrega', funcionario_id, selecao, motivo, observacoes, usuario]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        func, itens, obs = conferir_itens(conn, funcionario_id, selecao, motivo, observacoes)
        eid = conn.execute('''INSERT INTO epi_entregas
            (funcionario_id,funcionario_nome,funcionario_funcao,criado_em,usuario,motivo,observacoes)
            VALUES (?,?,?,?,?,?,?)''', (func['id'], func['nome'], func.get('funcao') or '',
            agora_br().isoformat(timespec='seconds'), usuario, motivo, obs)).lastrowid
        for item in itens:
            ok, error = movimentar(conn, item['id'], item['entregar'], 'EPI → '+func['nome'],
                f'Entrega EPI #{eid} · {motivo}', usuario, saida=True, commit=False, funcionario_id=func['id'])
            if not ok:
                raise ValidationError(error)
            mid = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
            conn.execute('INSERT INTO epi_entrega_itens(entrega_id,movimento_id) VALUES (?,?)', (eid, mid))
        confirmar_operacao(conn, chave, payload, {'id': eid})
        return eid


def fotos(conn):
    return {r['estoque_id']: r['foto_id'] for r in conn.execute(
        "SELECT estoque_id,MAX(id) AS foto_id FROM epi_arquivos WHERE tipo='foto' GROUP BY estoque_id")}


def grupos(items):
    resultado = OrderedDict()
    for item in sorted(items, key=lambda i: (_normalizar(i.get('epi_grupo') or 'Sem categoria'), _normalizar(i['produto']), i['id'])):
        resultado.setdefault(item.get('epi_grupo') or 'Sem categoria', []).append(item)
    return resultado


def entregas(conn, funcionario_id=None):
    """Uma saída antiga continua individual; nenhuma data é usada para inventar agrupamentos."""
    registros = db.get_epi_entregas(conn, funcionario_id)
    retidos = {r['funcionario_id'] for r in db.get_funcionarios_com_epi(conn)}
    vinculos = {r['movimento_id']: r['entrega_id'] for r in conn.execute('SELECT * FROM epi_entrega_itens')}
    novas = {r['id']: dict(r) for r in conn.execute('SELECT * FROM epi_entregas')}
    anexos = {r['entrega_ref']: dict(r) for r in conn.execute(
        "SELECT entrega_ref,MAX(id) AS arquivo_id,COUNT(*) AS versoes FROM epi_arquivos WHERE tipo='comprovante' GROUP BY entrega_ref")}
    devolvidas = {r['movimento_id']: r['quantidade'] for r in conn.execute(
        'SELECT movimento_id,SUM(quantidade) AS quantidade FROM epi_devolucoes GROUP BY movimento_id')}
    result = OrderedDict()
    for raw in registros:
        if raw['funcionario_id'] not in retidos:
            continue
        item = preparar_entrega(raw)
        eid = vinculos.get(item['id'])
        ref = f'e{eid}' if eid else f'm{item["id"]}'
        if ref not in result:
            novo = novas.get(eid, {})
            result[ref] = {'ref': ref, 'novo': bool(eid), 'id': eid or item['id'],
                'funcionario_id': item['funcionario_id'],
                'nome': novo.get('funcionario_nome') or item['funcionario_nome_exibicao'],
                'funcao': novo.get('funcionario_funcao') or item['funcionario_funcao_exibicao'],
                'timestamp': novo.get('criado_em') or item['timestamp'],
                'usuario': novo.get('usuario') or item.get('usuario'),
                'motivo': novo.get('motivo') or 'Entrega avulsa',
                'observacoes': novo.get('observacoes') or '', 'itens': [],
                'arquivo': anexos.get(ref),
                'documento_status': 'Anexado' if ref in anexos else 'Pendente' if eid else 'Não informado'}
        item['devolvida'] = devolvidas.get(item['id'], 0)
        try:
            item['restante_devolucao'] = max(0, numero(item['quantidade']) - item['devolvida'])
        except ValidationError:
            item['restante_devolucao'] = 0
        result[ref]['itens'].append(item)
    return list(result.values())


def obter_entrega(conn, ref):
    if not isinstance(ref, str) or not ref or ref[0] not in ('e','m'):
        raise ValidationError('Entrega não encontrada.')
    ident = identificador(ref[1:])
    if ref != ref[0]+str(ident):
        raise ValidationError('Entrega não encontrada.')
    result = next((e for e in entregas(conn) if e['ref'] == ref), None)
    if result is None:
        raise ValidationError('Entrega não encontrada ou fora do período de retenção.')
    return result


def devolucoes(conn, ref=None, *, entregas_visiveis=None):
    lista = [dict(r) for r in conn.execute('''SELECT d.*,m.produto,m.unidade_snapshot,m.funcionario_nome,
        COALESCE('e'||i.entrega_id,'m'||m.id) AS entrega_ref FROM epi_devolucoes d
        JOIN estoque_movimentos m ON m.id=d.movimento_id
        LEFT JOIN epi_entrega_itens i ON i.movimento_id=m.id ORDER BY d.id DESC''')]
    refs = {e['ref'] for e in (entregas(conn) if entregas_visiveis is None else entregas_visiveis)}
    return [d for d in lista if d['entrega_ref'] in refs and (ref is None or d['entrega_ref'] == ref)]


def devolver(conn, ref, movimento_id, qtd, motivo, usuario, *, chave):
    payload = ['epi_devolver', ref, movimento_id, qtd, motivo, usuario]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        entrega = obter_entrega(conn, ref)
        mid = identificador(movimento_id)
        item = next((i for i in entrega['itens'] if i['id'] == mid), None)
        if item is None:
            raise ValidationError('Selecione um item desta entrega.')
        motivo = texto(motivo, 'Motivo da devolução', 500, 5)
        amount = quantidade(qtd, item['unidade_snapshot'])
        devolvido = conn.execute('SELECT quantidade FROM epi_devolucoes WHERE movimento_id=?', (mid,)).fetchall()
        total = sum((Decimal(str(r[0])) for r in devolvido), Decimal(0)) + Decimal(str(amount))
        if total > Decimal(str(numero(item['quantidade']))):
            raise ValidationError('A quantidade supera o que ainda pode ser devolvido nesta entrega.')
        did = conn.execute('''INSERT INTO epi_devolucoes
            (movimento_id,quantidade,motivo,criado_em,usuario) VALUES (?,?,?,?,?)''',
            (mid, amount, motivo, agora_br().isoformat(timespec='seconds'), usuario)).lastrowid
        confirmar_operacao(conn, chave, payload, {'id': did})
        return did


def avaliar_devolucao(conn, id_, decisao, parecer, usuario, *, chave):
    payload = ['epi_avaliar', id_, decisao, parecer, usuario]
    with transacao(conn):
        if resultado_anterior(conn, chave, payload) is not None:
            return
        dev = next((d for d in devolucoes(conn) if d['id'] == identificador(id_)), None)
        if not dev or dev['estado'] != 'A conferir':
            raise ValidationError('Devolução não encontrada ou já avaliada.')
        if decisao not in ('Reintegrado', 'Descartado'):
            raise ValidationError('Selecione o destino da devolução.')
        parecer = texto(parecer, 'Parecer da avaliação', 1000, 5)
        entrada = None
        if decisao == 'Reintegrado':
            mov = dict(conn.execute('SELECT * FROM estoque_movimentos WHERE id=?', (dev['movimento_id'],)).fetchone())
            item = _item(conn, mov['estoque_id'])
            if tipo_item(item) != 'EPI' or not mov.get('unidade_snapshot') or any(
                (item.get(a) or '') != (mov.get(b) or '') for a,b in
                [('unidade','unidade_snapshot'),('ca','ca'),('tamanho','item_tamanho')]):
                raise ValidationError('Cadastro, CA, tamanho ou unidade diferem da entrega. Confira o item antes de reintegrar.')
            ok, error = movimentar(conn, item['id'], dev['quantidade'], 'Devolução de EPI avaliada',
                f'Devolução #{id_} · {parecer}', usuario, commit=False)
            if not ok:
                raise ValidationError(error)
            entrada = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.execute('''UPDATE epi_devolucoes SET estado=?,parecer=?,avaliador=?,avaliado_em=?,entrada_id=?
            WHERE id=?''', (decisao, parecer, usuario, agora_br().isoformat(timespec='seconds'), entrada, id_))
        confirmar_operacao(conn, chave, payload, {'id': id_})
