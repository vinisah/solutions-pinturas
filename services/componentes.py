"""Cadastro de componentes com validação comum à criação e edição."""
import re

from exceptions import CampoObrigatorioError, FerramentaNotFoundError, ValidationError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao

STATUS = ('OK', 'Desgastado', 'Danificado', 'Substituído')


def ensure_schema(conn, add_column):
    add_column(conn, 'componentes', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS componentes_incrementa_versao
        AFTER UPDATE OF nome,status,quantidade,observacoes ON componentes
        WHEN NEW.versao=OLD.versao
        BEGIN UPDATE componentes SET versao=OLD.versao+1 WHERE id=NEW.id; END''')


def validar(dados):
    nome = str(dados.get('nome') or '').strip()
    if not nome:
        raise CampoObrigatorioError('nome do componente')
    if len(nome) > 200:
        raise ValidationError('Nome do componente: use até 200 caracteres.')
    quantidade = str(dados.get('quantidade', 1)).strip()
    if not re.fullmatch(r'[0-9]{1,7}', quantidade) or not 1 <= int(quantidade) <= 1_000_000:
        raise ValidationError('Quantidade deve ser um número inteiro entre 1 e 1.000.000.')
    status = dados.get('status', 'OK')
    if status not in STATUS:
        raise ValidationError('Selecione um estado válido para o componente.')
    observacoes = str(dados.get('observacoes') or '').strip()
    if len(observacoes) > 1000:
        raise ValidationError('Observações: use até 1.000 caracteres.')
    return nome, status, int(quantidade), observacoes


def criar(conn, ferramenta_id, dados, chave=None):
    valores = validar(dados)
    assinatura = ['cadastro_componente', ferramenta_id, *valores]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura)
        if anterior is not None:
            return anterior['id']
        if not conn.execute('SELECT 1 FROM ferramentas WHERE id=?', (ferramenta_id,)).fetchone():
            raise FerramentaNotFoundError(ferramenta_id)
        id_ = conn.execute('''INSERT INTO componentes
            (ferramenta_id,nome,status,quantidade,observacoes) VALUES (?,?,?,?,?)''',
            (ferramenta_id, *valores)).lastrowid
        confirmar_operacao(conn, chave, assinatura, {'id': id_})
        return id_


def editar(conn, id_, dados, versao=None):
    with transacao(conn):
        atual = conn.execute('SELECT * FROM componentes WHERE id=?', (id_,)).fetchone()
        if not atual:
            raise ValidationError('Componente não encontrado. Atualize a lista.')
        conferir_versao(atual['versao'], versao)
        valores = validar({**dict(atual), **dados})
        conn.execute('UPDATE componentes SET nome=?,status=?,quantidade=?,observacoes=? WHERE id=?',
                     (*valores, id_))
