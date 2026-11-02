"""Cadastro de clientes com validação e proteção contra envios concorrentes."""
import re
from exceptions import ValidationError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao
from .documentos_brasileiros import normalizar_documento

CAMPOS = {'nome':200, 'cnpj_cpf':30, 'contato':200, 'telefone':50,
          'email':254, 'observacoes':3000}


def ensure_schema(conn, add_column):
    add_column(conn, 'clientes', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS clientes_incrementar_versao
        AFTER UPDATE OF nome,cnpj_cpf,contato,telefone,email,observacoes,ativo ON clientes
        WHEN NEW.versao=OLD.versao
        BEGIN UPDATE clientes SET versao=OLD.versao+1 WHERE id=NEW.id; END''')


def _normalizar(dados, documento_anterior=None):
    result = {}
    preservar_documento = (documento_anterior is not None
                           and dados.get('cnpj_cpf') == documento_anterior)
    for campo, limite in CAMPOS.items():
        if campo == 'cnpj_cpf' and preservar_documento:
            result[campo] = documento_anterior
            continue
        valor = str(dados.get(campo) or '').strip()
        if len(valor) > limite:
            raise ValidationError(f'{campo.capitalize()}: use até {limite} caracteres.')
        result[campo] = valor
    if not preservar_documento:
        result['cnpj_cpf'] = normalizar_documento(result['cnpj_cpf'])
    if not result['nome']:
        raise ValidationError('Nome do cliente é obrigatório.')
    if result['email'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', result['email']):
        raise ValidationError('Informe um e-mail válido ou deixe o campo vazio.')
    ativo = dados.get('ativo', 1)
    if ativo not in (0, 1, '0', '1', 'on', False, True):
        raise ValidationError('Situação do cliente inválida.')
    result['ativo'] = int(ativo in (1, '1', 'on', True))
    return result


def criar(conn, dados, chave=None):
    dados = _normalizar(dados)
    payload = ['criar_cliente', dados]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        campos = ','.join(dados)
        parametros = ','.join('?' for _ in dados)
        id_ = conn.execute(f'INSERT INTO clientes ({campos}) VALUES ({parametros})', list(dados.values())).lastrowid
        confirmar_operacao(conn, chave, payload, {'id':id_})
        return id_


def editar(conn, id_, dados, versao=None):
    with transacao(conn):
        row = conn.execute('SELECT * FROM clientes WHERE id=?', (id_,)).fetchone()
        if not row:
            raise ValidationError('Cliente não encontrado. Atualize a lista.')
        conferir_versao(row['versao'], versao)
        novos = _normalizar({**dict(row), **dados}, documento_anterior=row['cnpj_cpf'])
        campos = ','.join(c+'=?' for c in novos)
        conn.execute(f'UPDATE clientes SET {campos} WHERE id=?', list(novos.values()) + [id_])


def excluir(conn, id_, quem=''):
    import database as db
    with transacao(conn):
        snapshot = db._snapshot(conn, 'clientes', 'id=?', (id_,))
        if not snapshot:
            raise ValidationError('Cliente não encontrado. Atualize a lista.')
        if conn.execute('SELECT 1 FROM obras WHERE cliente_id=? LIMIT 1', (id_,)).fetchone():
            raise ValidationError('Cliente vinculado a obra. desative em vez de excluir.')
        from services.vinculos_arquivados import possui_vinculo
        if possui_vinculo(conn,('obra',),'cliente_id',id_):
            raise ValidationError('Cliente vinculado a uma obra na lixeira. Desative em vez de excluir para preservar a restauração.')
        db.arquivar(conn, 'cliente', id_, snapshot['pai']['nome'], snapshot, quem)
        conn.execute('DELETE FROM clientes WHERE id=?', (id_,))


def restaurar_arquivo(conn, snapshot):
    import database as db
    with transacao(conn, commit=False):
        if snapshot.get('_tabela') != 'clientes' or not isinstance(snapshot.get('pai'), dict):
            raise ValidationError('Arquivo de cliente inválido. Confira a restauração.')
        pai = dict(snapshot['pai'])
        id_ = pai.get('id')
        if type(id_) is not int or not 0 < id_ <= 9223372036854775807:
            raise ValidationError('Arquivo sem identificação válida do cliente.')
        if conn.execute('SELECT 1 FROM clientes WHERE id=?', (id_,)).fetchone():
            raise ValidationError('Já existe um cliente com a identificação original. Nenhum cadastro foi substituído.')
        pai['versao'] = int(pai.get('versao', 0)) + 1
        campos = ','.join(db._safe_ident(c) for c in pai)
        parametros = ','.join('?' for _ in pai)
        conn.execute(f'INSERT INTO clientes ({campos}) VALUES ({parametros})', list(pai.values()))
        return id_
