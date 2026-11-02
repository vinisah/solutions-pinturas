"""Transições de movimentação com releitura sob bloqueio e registro de eventos."""
import json
import secrets

from brasil import agora_br
from exceptions import ValidationError
from .transacoes import transacao, resultado_anterior, confirmar_operacao, assinatura
from validacao import normalizar_datas


def retirar_lote(conn, ferramenta_ids, dados, quem, chave=None):
    """Retirada e comprovante pertencem à mesma confirmação no banco."""
    import database as db
    try:
        raw_ids = [str(fid).strip() for fid in ferramenta_ids]
        if any(not fid.isascii() or not fid.isdecimal() for fid in raw_ids):
            raise ValueError()
        ids = list(dict.fromkeys(int(fid) for fid in raw_ids))
        rid = int(str(dados.get('responsavel_id', '')).strip())
        if not 0 < rid <= 9223372036854775807 or any(not 0 < fid <= 9223372036854775807 for fid in ids):
            raise ValueError()
    except (TypeError, ValueError):
        raise ValidationError('Selecione ferramentas e responsável válidos.') from None
    if not ids:
        raise ValidationError('Selecione ao menos uma ferramenta.')
    dados = normalizar_datas('movimentacoes', dados)
    destino = str(dados.get('destino') or '').strip()
    motivo = str(dados.get('motivo') or '').strip()
    if not destino or len(destino) > 200:
        raise ValidationError('Informe o destino com até 200 caracteres.')
    if not dados.get('data'):
        raise ValidationError('Informe a data da retirada.')
    if len(motivo) > 1000:
        raise ValidationError('Motivo: use até 1.000 caracteres.')
    dados = {**dados, 'destino': destino, 'motivo': motivo, 'responsavel_id': rid}
    assinatura = ['retirada_ferramentas', ids, rid, destino, dados['data'], dados.get('data_retorno') or '', motivo]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura)
        if anterior is not None:
            return anterior['movimentos'], anterior['numero']
        funcionario = db.get_funcionario(conn, rid)
        if not funcionario or funcionario.get('status') != 'Ativo' or funcionario.get('excluido_em'):
            raise ValidationError('O responsável não está ativo. Selecione um funcionário ativo.')
        dados['responsavel_nome'] = funcionario['nome']
        lote_id = secrets.token_hex(16)
        movimentos = []
        for fid in ids:
            ferramenta = db.get_ferramenta(conn, fid)
            if not ferramenta:
                raise ValidationError('Uma ferramenta selecionada não existe mais. Confira a seleção.')
            mov_id = db.insert_movimentacao(conn, {
                **dados, 'ferramenta_id': fid, 'lote_id': lote_id,
                'origem': ferramenta.get('local') or 'Depósito',
            }, commit=False)
            movimentos.append(mov_id)
            depois = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mov_id,)).fetchone())
            conn.execute('''INSERT INTO movimentacao_eventos
                (movimentacao_id,acao,usuario,criado_em,antes_json,depois_json)
                VALUES (?,'Retirada',?,?,'{}',?)''',
                (mov_id, quem, agora_br().isoformat(timespec='seconds'), json.dumps(depois, ensure_ascii=False)))
        numero = db.create_documento_retirada(conn, movimentos, quem, commit=False)
        if not numero:
            raise ValidationError('Não foi possível emitir o comprovante da retirada.')
        confirmar_operacao(conn, chave, assinatura, {'movimentos': movimentos, 'numero': numero})
        return movimentos, numero


def ensure_schema(conn, add_column):
    add_column(conn, 'documentos_retirada', 'versao', 'INTEGER NOT NULL DEFAULT 1')
    add_column(conn, 'documentos_retirada', 'situacao', "TEXT NOT NULL DEFAULT 'Vigente'")
    conn.execute('''CREATE TABLE IF NOT EXISTS documento_retirada_revisoes (
        documento_id INTEGER NOT NULL, versao INTEGER NOT NULL,
        criado_em TEXT NOT NULL, usuario TEXT NOT NULL, snapshot_json TEXT NOT NULL,
        PRIMARY KEY(documento_id,versao))''')
    add_column(conn, 'movimentacoes', 'devolvido_em', 'TEXT')
    add_column(conn, 'movimentacoes', 'devolvido_por', "TEXT DEFAULT ''")
    conn.execute('''CREATE TABLE IF NOT EXISTS movimentacao_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, movimentacao_id INTEGER NOT NULL,
        acao TEXT NOT NULL, usuario TEXT NOT NULL, criado_em TEXT NOT NULL,
        antes_json TEXT NOT NULL, depois_json TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mov_eventos ON movimentacao_eventos(movimentacao_id,id)')
    add_column(conn, 'movimentacao_eventos', 'justificativa', "TEXT NOT NULL DEFAULT ''")
    add_column(conn, 'documento_retirada_revisoes', 'justificativa', "TEXT NOT NULL DEFAULT ''")


def _ids_edicao(valores):
    try:
        textos = [str(v).strip() for v in (valores or [])]
        if any(not v.isascii() or not v.isdecimal() for v in textos):
            raise ValueError()
        ids = list(dict.fromkeys(int(v) for v in textos))
        if any(not 0 < v <= 9223372036854775807 for v in ids):
            raise ValueError()
        return ids
    except (ValueError, TypeError):
        raise ValidationError('Seleção inválida. Confira as ferramentas do lote.') from None


def versao_lote(lote):
    return assinatura(lote)


def pendencia_atual(conn, ferramenta_id):
    rows = conn.execute("SELECT * FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa' ORDER BY id", (ferramenta_id,)).fetchall()
    if len(rows) > 1:
        raise ValidationError('Há mais de uma retirada ativa para esta ferramenta. Confira o histórico antes de marcar a pendência.')
    if not rows:
        return None, ''
    mov = dict(rows[0])
    evento = conn.execute('SELECT MAX(id) FROM movimentacao_eventos WHERE movimentacao_id=?', (mov['id'],)).fetchone()[0]
    return mov, assinatura([mov, evento])


def marcar_pendencia(conn, ferramenta_id, valor, *, justificativa='', quem='', versao=None, chave=None, mov_id=None, funcionario_permitido=None):
    if not isinstance(valor, bool) and valor not in ('0', '1'):
        raise ValidationError('Selecione registrar ou remover a pendência.')
    valor = valor is True or valor == '1'
    justificativa = str(justificativa or '').strip()
    if not justificativa or len(justificativa) > 1000:
        raise ValidationError('Informe o motivo da pendência ou de sua remoção em até 1.000 caracteres.')
    dados = ['pendencia_ferramenta', ferramenta_id, valor, justificativa, versao, mov_id]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, dados)
        if anterior is not None:
            return anterior['mudou']
        mov, atual = pendencia_atual(conn, ferramenta_id)
        if funcionario_permitido is not None and (not mov or mov.get('responsavel_id') != funcionario_permitido):
            raise ValidationError('Seu perfil não permite alterar pendências de outro funcionário.')
        if not mov or (mov_id is not None and mov['id'] != mov_id):
            raise ValidationError('A retirada não está mais ativa. Reabra a ferramenta e confira o histórico.')
        if versao is not None and versao != atual:
            raise ValidationError('A retirada mudou após a abertura do formulário. Reabra e confira antes de marcar a pendência.')
        mudou = bool(mov.get('nao_devolvida')) != valor
        if mudou:
            conn.execute('UPDATE movimentacoes SET nao_devolvida=? WHERE id=?', (int(valor), mov['id']))
            _evento_edicao(conn, mov['id'], 'Pendência registrada' if valor else 'Pendência removida', quem, mov, justificativa)
        confirmar_operacao(conn, chave, dados, {'mudou': mudou})
        return mudou


def consultar_eventos(conn, *, lote_id='', antes=None, limite=50):
    """Paginação por ID conserva a sequência mesmo com eventos novos."""
    filtros, params = [], []
    chave_lote = "COALESCE(NULLIF(m.lote_id,''),'single-' || m.id)"
    if lote_id:
        filtros.append(f'{chave_lote}=?')
        params.append(lote_id)
    if antes is not None:
        filtros.append('e.id<?')
        params.append(antes)
    where = ' WHERE ' + ' AND '.join(filtros) if filtros else ''
    rows = conn.execute(f'''SELECT e.*, {chave_lote} AS lote_id
        FROM movimentacao_eventos e LEFT JOIN movimentacoes m ON m.id=e.movimentacao_id
        {where} ORDER BY e.id DESC LIMIT ?''', [*params, limite + 1]).fetchall()
    eventos = []
    for row in rows[:limite]:
        evento = dict(row)
        evento['antes'] = json.loads(evento.pop('antes_json'))
        evento['depois'] = json.loads(evento.pop('depois_json'))
        eventos.append(evento)
    return eventos, len(rows) > limite


def editar_lote(conn, lote_id, adicionar=None, corrigir=None, quem='', *,
                justificativa='', versao=None, chave=None, funcionario_permitido=None, pode_corrigir=True):
    """Reserva a escrita antes de conferir lote, seleção e disponibilidade."""
    import database as db
    adicionar, corrigir = _ids_edicao(adicionar), _ids_edicao(corrigir)
    justificativa = str(justificativa or '').strip()
    if not justificativa or len(justificativa) > 1000:
        raise ValidationError('Explique a alteração em até 1.000 caracteres.')
    if corrigir and not pode_corrigir:
        raise ValidationError('Apenas o administrador pode remover/corrigir ferramentas do lote.')
    if not adicionar and not corrigir:
        raise ValidationError('Selecione uma ferramenta para adicionar ou corrigir.')
    assinatura_edicao = ['editar_lote', lote_id, adicionar, corrigir, justificativa, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, assinatura_edicao)
        if anterior is not None:
            return tuple(anterior)
        lote = db.get_lote(conn, lote_id)
        if not lote or lote.get('status') != 'Ativa':
            raise ValidationError('Lote não encontrado ou já concluído.')
        if funcionario_permitido is not None and lote.get('responsavel_id') != funcionario_permitido:
            raise ValidationError('Você só pode editar movimentações no seu próprio nome.')
        if versao is not None and versao != versao_lote(lote):
            raise ValidationError('Este lote mudou após a abertura do formulário. Seu preenchimento foi mantido; reabra o lote e confira antes de salvar.')
        itens = {i['mov_id']: i for i in lote['itens']}
        if not set(corrigir) <= itens.keys():
            raise ValidationError('Uma ferramenta selecionada não pertence a este lote. Confira a seleção.')
        if any(itens[mid]['status'] != 'Ativa' for mid in corrigir):
            raise ValidationError('Uma ferramenta selecionada já foi devolvida. Reabra o lote antes de corrigir.')
        if adicionar and str(lote_id).startswith('single-'):
            raise ValidationError('Não dá para incluir ferramenta numa movimentação avulsa antiga. registre uma nova movimentação.')
        documento_id = None
        for mid in itens:
            doc = db.get_documento_retirada(conn, mid)
            if doc:
                documento_id = doc['id']
                break
        base = {campo: lote.get(campo) for campo in
                ('destino', 'responsavel_id', 'responsavel_nome', 'data', 'data_retorno', 'motivo')}
        if adicionar:
            responsavel = db.get_funcionario(conn, lote.get('responsavel_id'))
            if not responsavel or responsavel.get('status') != 'Ativo' or responsavel.get('excluido_em'):
                raise ValidationError('O responsável do lote não está ativo. Não é possível adicionar ferramentas.')
        for fid in adicionar:
            ferramenta = db.get_ferramenta(conn, fid)
            if not ferramenta:
                raise ValidationError('Uma ferramenta selecionada não existe mais. Confira a seleção.')
            mid = db.insert_movimentacao(conn, {**base, 'ferramenta_id': fid,
                'lote_id': lote_id, 'origem': ferramenta.get('local') or 'Depósito'}, commit=False)
            _evento_edicao(conn, mid, 'Inclusão no lote', quem, {}, justificativa)
        for mid in corrigir:
            antes = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone())
            conn.execute("UPDATE movimentacoes SET status='Corrigida',nao_devolvida=0 WHERE id=?", (mid,))
            conn.execute('''UPDATE ferramentas SET local=?,status='Disponível',
                responsavel_id=NULL,responsavel_nome='' WHERE id=? AND status NOT IN ('Manutenção','Para peças')
                AND NOT EXISTS (SELECT 1 FROM movimentacoes WHERE ferramenta_id=ferramentas.id
                    AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')))
                AND NOT EXISTS (SELECT 1 FROM manutencoes WHERE ferramenta_id=ferramentas.id AND status='Em Manutenção')''',
                (antes['origem'], antes['ferramenta_id']))
            _evento_edicao(conn, mid, 'Correção', quem, antes, justificativa)
        if documento_id and (adicionar or corrigir):
            _preservar_documento(conn, documento_id)
            db._sincronizar_documento_lote(conn, lote_id, documento_id)
            conn.execute('UPDATE documentos_retirada SET versao=versao+1 WHERE id=?', (documento_id,))
            _preservar_documento(conn, documento_id, quem, justificativa)
        confirmar_operacao(conn, chave, assinatura_edicao, [len(adicionar), len(corrigir)])
        return len(adicionar), len(corrigir)


def _preservar_documento(conn, documento_id, quem=None, justificativa=''):
    documento = dict(conn.execute('SELECT * FROM documentos_retirada WHERE id=?', (documento_id,)).fetchone())
    conn.execute('''INSERT OR IGNORE INTO documento_retirada_revisoes
        (documento_id,versao,criado_em,usuario,snapshot_json,justificativa) VALUES (?,?,?,?,?,?)''',
        (documento_id, documento['versao'],
         agora_br().isoformat(timespec='seconds') if quem is not None else documento.get('timestamp') or '',
         quem if quem is not None else documento.get('emitido_por') or '',
         json.dumps(documento, ensure_ascii=False), justificativa))


def _evento_edicao(conn, mid, acao, quem, antes, justificativa):
    depois = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone())
    conn.execute('''INSERT INTO movimentacao_eventos
        (movimentacao_id,acao,usuario,criado_em,antes_json,depois_json,justificativa) VALUES (?,?,?,?,?,?,?)''',
        (mid, acao, quem, agora_br().isoformat(timespec='seconds'),
         json.dumps(antes, ensure_ascii=False), json.dumps(depois, ensure_ascii=False), justificativa))


def _concluir(conn, id_, quem):
    mov = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (id_,)).fetchone()
    if not mov or mov['status'] != 'Ativa':
        return False
    quando = agora_br().isoformat(timespec='seconds')
    conn.execute("UPDATE movimentacoes SET status='Concluída',nao_devolvida=0,devolvido_em=?,devolvido_por=? WHERE id=?",
                 (quando, quem, id_))
    if mov['ferramenta_id']:
        # Registros legados conflitantes não podem liberar uma ferramenta que
        # ainda tenha outra retirada ativa ou uma manutenção aberta.
        conn.execute('''UPDATE ferramentas SET local=?,status='Disponível',
            responsavel_id=NULL,responsavel_nome='' WHERE id=? AND status NOT IN ('Manutenção','Para peças')
            AND NOT EXISTS (SELECT 1 FROM movimentacoes WHERE ferramenta_id=ferramentas.id
                AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')))
            AND NOT EXISTS (SELECT 1 FROM manutencoes WHERE ferramenta_id=ferramentas.id AND status='Em Manutenção')''',
            (mov['origem'], mov['ferramenta_id']))
    depois = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (id_,)).fetchone())
    conn.execute('''INSERT INTO movimentacao_eventos
        (movimentacao_id,acao,usuario,criado_em,antes_json,depois_json) VALUES (?,'Devolução',?,?,?,?)''',
        (id_, quem, quando, json.dumps(dict(mov), ensure_ascii=False), json.dumps(depois, ensure_ascii=False)))
    return True


def concluir(conn, id_, quem='', commit=True):
    with transacao(conn, commit=commit):
        return _concluir(conn, id_, quem)


def devolver_lote(conn, lote_id, selecionados, quem='', *, versao=None, chave=None, funcionario_permitido=None):
    from database import get_lote
    try:
        valores = [str(value).strip() for value in selecionados]
        if any(not value.isascii() or not value.isdecimal() for value in valores):
            raise ValueError()
        ids = list(dict.fromkeys(int(value) for value in valores))
    except (TypeError, ValueError):
        raise ValidationError('Seleção de devolução inválida. Confira as ferramentas marcadas.') from None
    if any(not 0 < id_ <= 9223372036854775807 for id_ in ids):
        raise ValidationError('Seleção de devolução inválida.')
    with transacao(conn):
        dados = ['devolver_lote', lote_id, ids, quem, versao]
        anterior = resultado_anterior(conn, chave, dados)
        if anterior is not None:
            return anterior['devolvidas'], anterior['restantes']
        lote = get_lote(conn, lote_id)
        if funcionario_permitido is not None and (not lote or lote.get('responsavel_id') != funcionario_permitido):
            raise ValidationError('Você só pode devolver movimentações no seu próprio nome.')
        if not lote:
            raise ValidationError('Lote não encontrado. Atualize a lista.')
        if versao is not None and versao != versao_lote(lote):
            raise ValidationError('O lote mudou após a abertura da conferência. Reabra a página e confira novamente.')
        pertencem = {item['mov_id'] for item in lote['itens']}
        if not set(ids) <= pertencem:
            raise ValidationError('Uma ferramenta marcada não pertence a este lote. Confira a seleção.')
        if any(item['mov_id'] in ids and item['status'] == 'A conferir' for item in lote['itens']):
            raise ValidationError('Há uma situação desconhecida na seleção. Confira o histórico antes de registrar a devolução.')
        devolvidas = sum(_concluir(conn, id_, quem) for id_ in ids)
        atual = get_lote(conn, lote_id)
        restantes = atual['em_campo'] + atual['a_conferir']
        confirmar_operacao(conn, chave, dados, {'devolvidas': devolvidas, 'restantes': restantes})
        return devolvidas, restantes
