"""Conferência explícita de situações legadas, sem inferir datas ou devoluções."""
import json

from brasil import agora_br, hoje_br, data_iso
from exceptions import ValidationError
from .transacoes import transacao, assinatura, resultado_anterior, confirmar_operacao
from .movimentacoes import _preservar_documento

CONHECIDAS = ('Ativa', 'Concluída', 'Corrigida')


def arquivo_regularizado(conn, arquivado, ferramenta_id):
    """Permite restaurar arquivo incerto somente após conferência auditada viva.

    O snapshot da lixeira permanece intacto; não basta mudar o status por fora.
    """
    mid = arquivado.get('id')
    if type(mid) is not int or not 0 < mid <= 9223372036854775807:
        return False
    atual = conn.execute('SELECT * FROM movimentacoes WHERE id=? AND ferramenta_id=?',
                         (mid, ferramenta_id)).fetchone()
    if not atual or atual['status'] not in ('Concluída', 'Corrigida'):
        return False
    evento = conn.execute("SELECT antes_json,depois_json FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Regularização' ORDER BY id DESC LIMIT 1",
                          (mid,)).fetchone()
    if not evento:
        return False
    try:
        antes, depois = json.loads(evento['antes_json']), json.loads(evento['depois_json'])
        return (isinstance(antes, dict) and isinstance(depois, dict)
                and bool(depois.get('conferencia'))
                and all(antes.get(campo) == valor for campo, valor in arquivado.items())
                and all(depois.get(campo) == valor for campo, valor in dict(atual).items()))
    except (TypeError, ValueError):
        return False


def conferencia(conn, mov_id):
    import database as db
    if type(mov_id) is not int or not 0 < mov_id <= 9223372036854775807:
        raise ValidationError('Identificação de movimentação inválida.')
    row = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mov_id,)).fetchone()
    if not row:
        raise ValidationError('Movimentação não encontrada. Atualize a lista.')
    mov = dict(row)
    ferramenta = db.get_ferramenta(conn, mov['ferramenta_id']) if mov['ferramenta_id'] else {}
    outras = [dict(r) for r in conn.execute('SELECT * FROM movimentacoes WHERE ferramenta_id=? AND id!=? ORDER BY id',
                                           (mov['ferramenta_id'], mov_id))]
    pendentes = [r for r in outras if r['status'] not in ('Concluída', 'Corrigida')]
    manutencoes = [dict(r) for r in conn.execute("SELECT * FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção' ORDER BY id",
                                               (mov['ferramenta_id'],))]
    documento = db.get_documento_retirada(conn, mov_id)
    atualiza = bool(ferramenta and not pendentes and not manutencoes and ferramenta['status'] not in ('Manutenção', 'Para peças'))
    return {'mov': mov, 'ferramenta': ferramenta, 'pendentes': pendentes, 'manutencoes': manutencoes,
            'documento': documento, 'lote_id': db._lote_key(mov), 'pode_disponibilizar': atualiza,
            'versao': assinatura([mov, ferramenta, outras, manutencoes, documento])}


def regularizar(conn, mov_id, dados, *, quem, versao, chave=None, funcionario_permitido=None):
    import database as db
    situacao = dados.get('situacao')
    motivo = str(dados.get('justificativa') or '').strip()
    local = str(dados.get('local_confirmado') or '').strip()
    sem_data = dados.get('sem_data') in (True, '1')
    retorno = str(dados.get('data_devolucao') or '').strip()
    recebido_por = str(dados.get('recebido_por') or '').strip()
    if situacao not in CONHECIDAS:
        raise ValidationError('Selecione a situação confirmada para esta movimentação.')
    if not motivo or len(motivo) > 1000:
        raise ValidationError('Explique a conferência em até 1.000 caracteres.')
    if not quem or dados.get('confirmado') not in (True, '1'):
        raise ValidationError('Confirme que verificou a situação real e os registros relacionados.')
    if len(local) > 200:
        raise ValidationError('Local confirmado: use até 200 caracteres.')
    if len(recebido_por) > 200:
        raise ValidationError('Quem recebeu: use até 200 caracteres.')
    if situacao != 'Concluída' and (retorno or sem_data or recebido_por):
        raise ValidationError('Dados de devolução só devem ser preenchidos para uma ferramenta devolvida.')
    if sem_data and retorno:
        raise ValidationError('Informe a data de devolução ou marque data desconhecida, sem combinar as opções.')
    if situacao == 'Concluída' and not sem_data:
        try:
            retorno = data_iso(retorno, obrigatoria=True, campo='Data real de devolução')
        except ValueError as error:
            raise ValidationError(str(error)) from None
        if retorno > hoje_br().isoformat():
            raise ValidationError('A devolução confirmada não pode estar no futuro.')
    payload = ['regularizar_movimentacao', mov_id, situacao, motivo, local, sem_data, retorno,
               str(dados.get('responsavel_id') or ''), recebido_por, quem, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior
        estado = conferencia(conn, mov_id)
        mov, ferramenta = estado['mov'], estado['ferramenta']
        if funcionario_permitido is not None:
            if mov.get('responsavel_id') != funcionario_permitido or (situacao == 'Ativa' and str(dados.get('responsavel_id')) != str(funcionario_permitido)):
                raise ValidationError('Seu perfil só permite corrigir registros no próprio nome.')
        if not versao or versao != estado['versao']:
            raise ValidationError('Os registros mudaram após a abertura da conferência. Reabra e confira os dados atuais.')
        if mov['status'] in CONHECIDAS:
            raise ValidationError('Esta movimentação já tem situação definida. Use o fluxo normal de devolução ou correção.')
        if retorno:
            try:
                saida = data_iso(mov.get('data'))
            except ValueError:
                saida = ''
            if saida and retorno < saida:
                raise ValidationError('A devolução não pode ser anterior à saída registrada.')
        if situacao == 'Ativa':
            if not ferramenta:
                raise ValidationError('A ferramenta não está cadastrada. Não é possível confirmar uma retirada ativa sem ela.')
            if not estado['pode_disponibilizar']:
                raise ValidationError('Há outra retirada pendente ou manutenção. Regularize os registros relacionados antes de confirmar esta retirada ativa.')
            try:
                rid = str(dados.get('responsavel_id') or '')
                if not rid.isascii() or not rid.isdecimal() or not 0 < int(rid) <= 9223372036854775807:
                    raise ValueError()
                responsavel = db.get_funcionario(conn, int(rid))
            except (TypeError, ValueError):
                responsavel = {}
            if not responsavel or responsavel.get('status') != 'Ativo' or responsavel.get('excluido_em'):
                raise ValidationError('Selecione o funcionário ativo que está com a ferramenta.')
            if not local:
                raise ValidationError('Informe o local atual confirmado da ferramenta.')
            conn.execute("UPDATE movimentacoes SET status='Ativa',destino=?,responsavel_id=?,responsavel_nome=?,devolvido_em=NULL,devolvido_por='' WHERE id=?",
                         (local, responsavel['id'], responsavel['nome'], mov_id))
            conn.execute("UPDATE ferramentas SET status='Em Uso',local=?,responsavel_id=?,responsavel_nome=? WHERE id=?",
                         (local, responsavel['id'], responsavel['nome'], ferramenta['id']))
        else:
            if estado['pode_disponibilizar'] and not local:
                raise ValidationError('Informe o local onde confirmou que a ferramenta está disponível.')
            conn.execute('UPDATE movimentacoes SET status=?,nao_devolvida=0,devolvido_em=?,devolvido_por=? WHERE id=?',
                         (situacao, retorno or None, recebido_por if situacao == 'Concluída' else '', mov_id))
            if estado['pode_disponibilizar']:
                conn.execute("UPDATE ferramentas SET status='Disponível',local=?,responsavel_id=NULL,responsavel_nome='' WHERE id=?",
                             (local, ferramenta['id']))
        depois = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mov_id,)).fetchone())
        depois['conferencia'] = {
            'data_devolucao_desconhecida': sem_data,
            'ferramenta_atualizada': estado['pode_disponibilizar'],
            'ferramenta_antes': ferramenta,
            'ferramenta_depois': db.get_ferramenta(conn, ferramenta['id']) if ferramenta else {},
        }
        conn.execute('''INSERT INTO movimentacao_eventos
            (movimentacao_id,acao,usuario,criado_em,antes_json,depois_json,justificativa)
            VALUES (?,'Regularização',?,?,?,?,?)''',
            (mov_id, quem, agora_br().isoformat(timespec='seconds'),
             json.dumps(mov, ensure_ascii=False), json.dumps(depois, ensure_ascii=False), motivo))
        documento = estado['documento']
        if documento:
            _preservar_documento(conn, documento['id'])
            db._sincronizar_documento_lote(conn, estado['lote_id'], documento['id'])
            conn.execute('UPDATE documentos_retirada SET versao=versao+1 WHERE id=?', (documento['id'],))
            _preservar_documento(conn, documento['id'], quem, motivo)
        resultado = {'situacao': situacao, 'lote_id': estado['lote_id'],
                     'ferramenta_cadastrada': bool(ferramenta),
                     'ferramenta_atualizada': estado['pode_disponibilizar']}
        confirmar_operacao(conn, chave, payload, resultado)
        return resultado
