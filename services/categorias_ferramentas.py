"""Nomes de categorias e seus nomes anteriores, preservando a identidade histórica."""
from brasil import agora_br
from exceptions import ValidationError
from .consulta_movimentacoes import normalizar
from .familias_ferramentas import salvar as salvar_familia
from .transacoes import transacao


def ensure_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS categorias_ferramenta_aliases (
        nome TEXT PRIMARY KEY, categoria_id INTEGER NOT NULL, criado_em TEXT NOT NULL
    )''')


def _nome(value):
    value = ' '.join(str(value or '').split())
    if not value or len(value) > 100:
        raise ValidationError('Informe um nome de categoria com até 100 caracteres.')
    return value


def _validar_nome(conn, nome, categoria_id=None):
    chave = normalizar(nome)
    for row in conn.execute('SELECT id,nome FROM categorias_ferramenta'):
        if row['id'] != categoria_id and normalizar(row['nome']) == chave:
            raise ValidationError('Já existe uma categoria com esse nome. Categorias não são mescladas automaticamente.')
    for row in conn.execute('SELECT nome,categoria_id FROM categorias_ferramenta_aliases'):
        if row['categoria_id'] != categoria_id and normalizar(row['nome']) == chave:
            raise ValidationError('Esse nome pertence ao histórico de outra categoria. Use um nome diferente.')


def adicionar(conn, nome):
    nome = _nome(nome)
    with transacao(conn):
        _validar_nome(conn, nome)
        conn.execute('INSERT INTO categorias_ferramenta(nome) VALUES (?)', (nome,))


def salvar(conn, categoria_id, anterior, nome, familia, familia_anterior, *, commit=True):
    nome = _nome(nome)
    with transacao(conn, commit=commit):
        row = conn.execute('SELECT id,nome,familia FROM categorias_ferramenta WHERE id=?', (categoria_id,)).fetchone()
        if row is None or row['nome'] != anterior:
            raise ValidationError('A categoria foi alterada ou removida. Reabra a página antes de salvar.')
        _validar_nome(conn, nome, row['id'])
        if nome != anterior and conn.execute('SELECT 1 FROM ferramentas WHERE tipo=?', (nome,)).fetchone():
            raise ValidationError('Existem ferramentas com o nome de destino. Confira os cadastros antes de renomear.')
        # A validação da família e a mudança de nome pertencem à mesma transação.
        salvar_familia(conn, anterior, familia, familia_anterior, commit=False)
        if nome != anterior:
            conn.execute('''INSERT OR IGNORE INTO categorias_ferramenta_aliases(nome,categoria_id,criado_em)
                VALUES (?,?,?)''', (anterior, row['id'], agora_br().isoformat(timespec='seconds')))
            conn.execute('UPDATE categorias_ferramenta SET nome=? WHERE id=?', (nome, row['id']))
            conn.execute('UPDATE ferramentas SET tipo=? WHERE tipo=?', (nome, anterior))
        # Movimentações, documentos, manutenção e lixeira mantêm os snapshots originais.
        return nome


def remover(conn, nome):
    with transacao(conn):
        row = conn.execute('SELECT id FROM categorias_ferramenta WHERE nome=?', (nome,)).fetchone()
        if row is None:
            raise ValidationError('A categoria não existe mais. Reabra a página.')
        if conn.execute('SELECT 1 FROM ferramentas WHERE tipo=?', (nome,)).fetchone():
            raise ValidationError('Esta categoria tem ferramentas cadastradas. Renomeie a categoria ou confira as ferramentas antes de remover.')
        if conn.execute('SELECT 1 FROM categorias_ferramenta_aliases WHERE categoria_id=?', (row['id'],)).fetchone():
            raise ValidationError('Esta categoria possui nomes históricos. Mantenha o cadastro para preservar a recuperação das ferramentas.')
        conn.execute('DELETE FROM categorias_ferramenta WHERE id=?', (row['id'],))


def tipo_para_restauracao(conn, tipo):
    row = conn.execute('''SELECT c.nome FROM categorias_ferramenta_aliases a
        JOIN categorias_ferramenta c ON c.id=a.categoria_id WHERE a.nome=?''', (tipo,)).fetchone()
    return row['nome'] if row else tipo
