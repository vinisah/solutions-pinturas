"""Destinação para peças e reavaliação explícita, sem criar retiradas."""
import json

from brasil import agora_br
from exceptions import ValidationError, FerramentaNotFoundError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao

STATUS = 'Para peças'


def ensure_schema(conn, add_column):
    # Registros antigos conservam resultado desconhecido, sem presumir reparo.
    add_column(conn, 'manutencoes', 'resultado', 'TEXT')
    add_column(conn, 'manutencoes', 'concluido_por', 'TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS ferramenta_pecas_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ferramenta_ref_id INTEGER NOT NULL, ferramenta_label TEXT NOT NULL,
        manutencao_ref_id INTEGER, acao TEXT NOT NULL, criado_em TEXT NOT NULL,
        usuario TEXT NOT NULL, motivo TEXT NOT NULL, local TEXT NOT NULL,
        antes_json TEXT NOT NULL, depois_json TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pecas_ferramenta ON ferramenta_pecas_eventos(ferramenta_ref_id,id)')


def conferir_sem_retirada(conn, fid):
    if conn.execute('''SELECT 1 FROM movimentacoes WHERE ferramenta_id=?
            AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')) LIMIT 1''', (fid,)).fetchone():
        raise ValidationError('Há retirada ativa ou situação a conferir. Registre a devolução ou regularize a movimentação primeiro.')


def validar_destino(dados, quem):
    local = str(dados.get('local_armazenamento') or '').strip()
    motivo = str(dados.get('justificativa') or '').strip()
    if not local or len(local) > 200:
        raise ValidationError('Informe o local de armazenamento com até 200 caracteres.')
    if not motivo or len(motivo) > 1000:
        raise ValidationError('Informe a justificativa com até 1.000 caracteres.')
    if not quem:
        raise ValidationError('Não foi possível identificar quem está registrando a destinação.')
    if dados.get('confirmado') not in (True, '1'):
        raise ValidationError('Confirme que verificou a ferramenta e o local informado.')
    return local, motivo


def registrar_evento(conn, antes, acao, motivo, local, quem, manutencao_id=None):
    depois = dict(conn.execute('SELECT * FROM ferramentas WHERE id=?', (antes['id'],)).fetchone())
    conn.execute('''INSERT INTO ferramenta_pecas_eventos
        (ferramenta_ref_id,ferramenta_label,manutencao_ref_id,acao,criado_em,usuario,motivo,local,antes_json,depois_json)
        VALUES (?,?,?,?,?,?,?,?,?,?)''', (antes['id'], f"{antes['tipo']} {antes['numero_tipo']}",
        manutencao_id, acao, agora_br().isoformat(timespec='seconds'), quem, motivo, local,
        json.dumps(dict(antes),ensure_ascii=False), json.dumps(depois,ensure_ascii=False)))


def destinar(conn, fid, dados, *, quem, versao, chave=None):
    local, motivo = validar_destino(dados, quem)
    assinatura = ['destinar_pecas', fid, local, motivo, quem, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura)
        if anterior is not None:
            return anterior
        ferramenta = conn.execute('SELECT * FROM ferramentas WHERE id=?', (fid,)).fetchone()
        if not ferramenta:
            raise FerramentaNotFoundError(fid)
        conferir_versao(ferramenta['versao'], versao)
        conferir_sem_retirada(conn, fid)
        if ferramenta['status'] == 'Manutenção' or conn.execute(
                "SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção'", (fid,)).fetchone():
            raise ValidationError('Conclua a manutenção aberta com o resultado Sem conserto — aproveitar peças.')
        if ferramenta['status'] != 'Disponível':
            raise ValidationError('A ferramenta não está disponível para esta destinação. Confira a situação atual.')
        conn.execute("UPDATE ferramentas SET status=?,local=?,responsavel_id=NULL,responsavel_nome='' WHERE id=?", (STATUS,local,fid))
        registrar_evento(conn, ferramenta, 'Destinada para peças', motivo, local, quem)
        resultado = {'status':STATUS}
        confirmar_operacao(conn, chave, assinatura, resultado)
        return resultado


def reavaliar(conn, fid, dados, *, quem, versao, chave=None):
    """A rota é exclusiva de administrador. Reavaliação abre manutenção, nunca libera uso."""
    from .manutencoes import _registrar_abertura
    local, motivo = validar_destino(dados, quem)
    assinatura = ['reavaliar_pecas', fid, local, motivo, quem, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura)
        if anterior is not None:
            return anterior
        ferramenta = conn.execute('SELECT * FROM ferramentas WHERE id=?', (fid,)).fetchone()
        if not ferramenta:
            raise FerramentaNotFoundError(fid)
        conferir_versao(ferramenta['versao'], versao)
        conferir_sem_retirada(conn, fid)
        if ferramenta['status'] != STATUS:
            raise ValidationError('Somente uma ferramenta destinada para peças pode ser reavaliada por esta ação.')
        if conn.execute("SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção'", (fid,)).fetchone():
            raise ValidationError('Já existe uma manutenção aberta. Confira os registros.')
        mid = _registrar_abertura(conn, ferramenta)
        conn.execute('UPDATE ferramentas SET local=? WHERE id=?', (local,fid))
        registrar_evento(conn, ferramenta, 'Enviada para reavaliação', motivo, local, quem, mid)
        resultado = {'status':'Manutenção','manutencao_id':mid}
        confirmar_operacao(conn, chave, assinatura, resultado)
        return resultado
