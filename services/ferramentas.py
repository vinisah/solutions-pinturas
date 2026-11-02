"""Cadastro de ferramentas; movimentações e manutenção controlam o estado."""
from brasil import hoje_br
from exceptions import CampoObrigatorioError, FerramentaNotFoundError, ValidationError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao


def ensure_schema(conn, add_column):
    add_column(conn, 'ferramentas', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS ferramentas_incrementa_versao
        AFTER UPDATE OF tipo,numero_tipo,status,local,responsavel_id,responsavel_nome,marca,observacoes
        ON ferramentas WHEN NEW.versao=OLD.versao
        BEGIN UPDATE ferramentas SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    conn.execute('CREATE TABLE IF NOT EXISTS ferramentas_sequencias (tipo TEXT PRIMARY KEY, ultimo INTEGER NOT NULL)')
    # A tabela antiga permanece por compatibilidade; arquivos excluídos não
    # reservam números. A criação calcula MAX dos cadastros atuais sob bloqueio.


def _texto(dados, campo, limite, padrao=''):
    value = str(dados.get(campo, padrao) or '').strip()
    if len(value) > limite:
        raise ValidationError(f'{campo.capitalize()}: use até {limite} caracteres.')
    return value


def criar(conn, dados, chave=None):
    tipo = _texto(dados, 'tipo', 200)
    if not tipo:
        raise CampoObrigatorioError('tipo')
    if dados.get('status', 'Disponível') != 'Disponível':
        raise ValidationError('Cadastre a ferramenta disponível e registre a retirada ou manutenção na área correspondente.')
    if dados.get('responsavel_id'):
        raise ValidationError('Para atribuir um responsável, registre uma retirada em Movimentações.')
    marca = _texto(dados, 'marca', 200)
    local = _texto(dados, 'local', 200, 'Depósito') or 'Depósito'
    obs = _texto(dados, 'observacoes', 1000)
    assinatura = ['cadastro_ferramenta', tipo, marca, local, obs]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura)
        if anterior is not None:
            return anterior['id']
        if not conn.execute('SELECT 1 FROM categorias_ferramenta WHERE nome=?', (tipo,)).fetchone():
            raise ValidationError(f"Tipo '{tipo}' não está cadastrado em categorias.")
        maximo = conn.execute('SELECT COALESCE(MAX(numero_tipo),0) FROM ferramentas WHERE tipo=?', (tipo,)).fetchone()[0]
        numero = maximo + 1
        conn.execute('''INSERT INTO ferramentas_sequencias(tipo,ultimo) VALUES (?,?)
            ON CONFLICT(tipo) DO UPDATE SET ultimo=excluded.ultimo''', (tipo, numero))
        id_ = conn.execute('''INSERT INTO ferramentas
            (tipo,numero_tipo,status,local,responsavel_id,responsavel_nome,marca,observacoes,data_cadastro)
            VALUES (?,?,'Disponível',?,NULL,'',?,?,?)''',
            (tipo, numero, local, marca, obs, hoje_br().isoformat())).lastrowid
        confirmar_operacao(conn, chave, assinatura, {'id': id_})
        return id_


def editar(conn, id_, dados, versao=None):
    with transacao(conn):
        row = conn.execute('SELECT * FROM ferramentas WHERE id=?', (id_,)).fetchone()
        if not row:
            raise FerramentaNotFoundError(id_)
        atual = dict(row)
        conferir_versao(atual['versao'], versao)
        status = dados.get('status', atual['status'])
        if status != atual['status']:
            raise ValidationError('Altere a situação pela retirada/devolução em Movimentações ou pelo registro de Manutenção.')
        raw_id = dados.get('responsavel_id', atual['responsavel_id'])
        if str(raw_id or '') != str(atual['responsavel_id'] or ''):
            raise ValidationError('Altere o responsável pelo fluxo de Movimentações.')
        local = _texto(dados, 'local', 200, atual['local']) or 'Depósito'
        ativa = conn.execute("SELECT 1 FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa'", (id_,)).fetchone()
        aberta = conn.execute("SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção'", (id_,)).fetchone()
        if (ativa or aberta or atual['status'] != 'Disponível') and local != atual['local']:
            raise ValidationError('Registre a movimentação ou conclua a manutenção antes de alterar o local.')
        marca = _texto(dados, 'marca', 200, atual['marca'])
        obs = _texto(dados, 'observacoes', 1000, atual['observacoes'])
        conn.execute('UPDATE ferramentas SET local=?,marca=?,observacoes=? WHERE id=?',
                     (local, marca, obs, id_))
