"""Manutenção: abertura e conclusão com estado conferido sob bloqueio de escrita."""
from brasil import hoje_br, parse_numero
from exceptions import ValidationError, CampoObrigatorioError, FerramentaNotFoundError
from .transacoes import transacao, assinatura, resultado_anterior, confirmar_operacao


def abrir(conn, dados):
    try:
        fid = int(dados.get('ferramenta_id'))
    except (TypeError, ValueError):
        raise ValidationError('Selecione uma ferramenta válida.') from None
    with transacao(conn):
        ferramenta = conn.execute('SELECT * FROM ferramentas WHERE id=?', (fid,)).fetchone()
        if not ferramenta:
            raise FerramentaNotFoundError(fid)
        if ferramenta['status'] == 'Para peças':
            raise ValidationError('Ferramenta destinada para peças. Somente um administrador pode iniciar uma reavaliação.')
        ativa = conn.execute("SELECT 1 FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa'", (fid,)).fetchone()
        if ferramenta['status'] == 'Em Uso' or ativa:
            raise ValidationError('Ferramenta está em uso. registre a devolução antes de enviar para manutenção.')
        aberta = conn.execute("SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção'", (fid,)).fetchone()
        if ferramenta['status'] == 'Manutenção' or aberta:
            raise ValidationError('Ferramenta já está em manutenção.')
        return _registrar_abertura(conn, ferramenta)


def _registrar_abertura(conn, ferramenta):
    """Usada dentro da transação de abertura ou da reavaliação autorizada."""
    fid = ferramenta['id']
    label = f"{ferramenta['tipo']} {ferramenta['numero_tipo']}"
    cur = conn.execute('''INSERT INTO manutencoes
            (ferramenta_id,ferramenta_ref_id,ferramenta_label,tipo,descricao,custo,
             data_entrada,data_retorno_prev,status,responsavel,observacoes)
            VALUES (?,?,?,'Não informado','',0,?,'','Em Manutenção','','')''',
            (fid, fid, label, hoje_br().isoformat()))
    conn.execute("UPDATE ferramentas SET status='Manutenção' WHERE id=?", (fid,))
    return cur.lastrowid


def _texto(dados, campo, label, limite, obrigatorio=True):
    value = str(dados.get(campo) or '').strip()
    if obrigatorio and not value:
        raise CampoObrigatorioError(label)
    if len(value) > limite:
        raise ValidationError(f'{label}: use até {limite} caracteres.')
    return value


def versao_conclusao(conn, id_):
    manutencao = conn.execute('SELECT * FROM manutencoes WHERE id=?', (id_,)).fetchone()
    if not manutencao:
        return ''
    fid = manutencao['ferramenta_id']
    ferramenta = conn.execute('SELECT * FROM ferramentas WHERE id=?', (fid,)).fetchone()
    movimentos = [dict(r) for r in conn.execute('SELECT * FROM movimentacoes WHERE ferramenta_id=? ORDER BY id', (fid,))]
    manutencoes = [dict(r) for r in conn.execute("SELECT * FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção' ORDER BY id", (fid,))]
    return assinatura([dict(manutencao), dict(ferramenta) if ferramenta else None, movimentos, manutencoes])


def concluir(conn, id_, dados, *, quem='', versao=None, chave=None):
    payload = ['concluir_manutencao', id_, dados, quem, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return True
        manutencao = conn.execute('SELECT * FROM manutencoes WHERE id=?', (id_,)).fetchone()
        if not manutencao:
            return False
        if manutencao['status'] == 'Concluida':
            return True
        if manutencao['status'] != 'Em Manutenção':
            raise ValidationError('Esta manutenção não está aberta para conclusão.')
        if versao is not None and (not versao or versao != versao_conclusao(conn, id_)):
            raise ValidationError('A manutenção ou a ferramenta mudou. Reabra o formulário e confira os dados antes de concluir.')
        # Chamadas internas antigas conservam o padrão; formulários HTTP exigem
        # escolha explícita, inclusive quando vierem de uma página desatualizada.
        resultado = dados.get('resultado', 'Reparada')
        if resultado not in ('Reparada', 'Para peças'):
            raise ValidationError('Selecione o resultado da manutenção.')
        servico = _texto(dados, 'descricao', 'serviço realizado', 1000)
        oficina = _texto(dados, 'responsavel', 'loja/oficina de manutenção', 200)
        observacoes = _texto(dados, 'observacoes', 'Observações', 1000, False)
        raw = dados.get('custo')
        if raw is None or str(raw).strip() == '':
            raise CampoObrigatorioError('custo')
        try:
            custo = parse_numero(raw)
        except ValueError:
            raise ValidationError('Custo de manutenção inválido.') from None
        if not 0 <= custo <= 1_000_000:
            raise ValidationError('Custo de manutenção deve ficar entre zero e R$ 1.000.000,00.')
        ferramenta = conn.execute('SELECT * FROM ferramentas WHERE id=?', (manutencao['ferramenta_id'],)).fetchone()
        if ferramenta and ferramenta['status'] == 'Para peças':
            raise ValidationError('A ferramenta já foi destinada para peças. Confira o histórico antes de encerrar este registro.')
        if resultado == 'Para peças':
            from .ferramentas_pecas import validar_destino, conferir_sem_retirada, registrar_evento
            local, motivo = validar_destino({**dados, 'justificativa':servico}, quem)
            if not ferramenta or ferramenta['status'] != 'Manutenção':
                raise ValidationError('A ferramenta não está em manutenção. Reabra os dados e confira a situação atual.')
            conferir_sem_retirada(conn, ferramenta['id'])
            if conn.execute("SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção' AND id!=?", (ferramenta['id'],id_)).fetchone():
                raise ValidationError('Há outra manutenção aberta para a ferramenta. Confira os registros antes de destiná-la para peças.')
        conn.execute('''UPDATE manutencoes SET status='Concluida',data_retorno_real=?,
            descricao=?,responsavel=?,custo=?,observacoes=?,resultado=?,concluido_por=? WHERE id=?''',
            (hoje_br().isoformat(), servico, oficina, custo, observacoes, resultado, quem or None, id_))
        if resultado == 'Para peças':
            conn.execute("UPDATE ferramentas SET status='Para peças',local=?,responsavel_id=NULL,responsavel_nome='' WHERE id=?", (local,ferramenta['id']))
            registrar_evento(conn, ferramenta, 'Destinada para peças', motivo, local, quem, id_)
        # Uma mudança posterior de estado não deve ser desfeita pelo fechamento
        # do registro de serviço. Retirada ativa também impede liberar a ferramenta.
        else:
            conn.execute('''UPDATE ferramentas SET status='Disponível',responsavel_id=NULL,responsavel_nome=''
                WHERE id=? AND status='Manutenção' AND NOT EXISTS
                (SELECT 1 FROM movimentacoes WHERE ferramenta_id=ferramentas.id
                 AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')))
                AND NOT EXISTS (SELECT 1 FROM manutencoes WHERE ferramenta_id=ferramentas.id AND status='Em Manutenção')''',
                (manutencao['ferramenta_id'],))
        confirmar_operacao(conn, chave, payload, {'concluida':True})
    return True
