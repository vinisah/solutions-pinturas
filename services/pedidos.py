"""Pedidos: confirmação de entrega e baixa de estoque numa única transação."""
from brasil import hoje_br, agora_br, parse_numero
from exceptions import ValidationError, CampoObrigatorioError, StatusInvalidoError
from .transacoes import transacao, resultado_anterior, confirmar_operacao
from .estoque import numero, tipo_item

STATUS_ITENS = {'Atendido', 'Parcial', 'Falta'}
ABERTOS = ('Pendente', 'Em Separação')


def ensure_schema(conn, add_column):
    add_column(conn, 'pedidos', 'baixa_estoque_em', 'TEXT')
    add_column(conn, 'pedido_itens', 'motivo_sem_estoque', "TEXT DEFAULT ''")


def criar(conn, solicitante, funcionario_id, obra, observacoes, itens, criado_por,
          obra_id=None, chave=None):
    import database as db
    solicitante = (solicitante or '').strip()
    if not solicitante:
        raise CampoObrigatorioError('solicitante')
    if not itens or len(itens) > 100:
        raise ValidationError('Pedido deve ter de 1 a 100 itens.')
    payload = ['criar_pedido', solicitante, funcionario_id, obra, observacoes, itens, criado_por, obra_id]
    with transacao(conn):
        previous = resultado_anterior(conn, chave, payload)
        if previous is not None:
            return previous['id']
        if obra_id and not db._obra_id_valida(conn, obra_id):
            raise ValidationError('Selecione uma obra válida.')
        if funcionario_id and not db._funcionario_id_valida(conn, funcionario_id):
            raise ValidationError('Selecione um funcionário ativo.')
        prepared = []
        linked_ids = set()
        for index, raw in enumerate(itens):
            entry = dict(raw)
            if not (entry.get('nome') or '').strip():
                raise CampoObrigatorioError(f'itens[{index}].nome')
            entry['quantidade'] = numero(entry.get('quantidade', 1), f'Quantidade do item {index+1}', positivo=True)
            if entry.get('item_id'):
                linked = db.get_estoque_item(conn, entry['item_id'])
                if not linked:
                    raise ValidationError(f"Item {index+1} não existe mais no estoque. Selecione novamente.")
                if linked['id'] in linked_ids:
                    raise ValidationError(f"{linked['produto']} aparece mais de uma vez. Some as quantidades em uma única linha.")
                linked_ids.add(linked['id'])
                entry.update(nome=linked['produto'], unidade=linked['unidade'], item_id=linked['id'],
                             tipo={'EPI': 'epi', 'Uniforme': 'uniforme'}.get(tipo_item(linked), 'material'))
            prepared.append(entry)
        cur = conn.execute('''INSERT INTO pedidos
            (solicitante,funcionario_id,obra,obra_id,observacoes,criado_por,data_pedido)
            VALUES (?,?,?,?,?,?,?)''', (solicitante, funcionario_id or None, obra, obra_id or None,
                                       observacoes, criado_por, hoje_br().isoformat()))
        id_ = cur.lastrowid
        for entry in prepared:
            conn.execute('''INSERT INTO pedido_itens(pedido_id,tipo,item_id,item_nome,quantidade,unidade)
                VALUES (?,?,?,?,?,?)''', (id_, entry.get('tipo', 'outro'), entry.get('item_id') or None,
                                         entry['nome'], entry['quantidade'], entry.get('unidade', 'UN')))
        confirmar_operacao(conn, chave, payload, {'id': id_})
    return id_


def concluir(conn, pedido_id, confirmacoes, *, usuario='Sistema', chave=None,
             obra_id=None, funcionario_id=None):
    import database as db
    payload = ['concluir_pedido', pedido_id, confirmacoes, usuario, obra_id, funcionario_id]
    with transacao(conn):
        previous = resultado_anterior(conn, chave, payload)
        if previous is not None:
            return previous['status']
        row = conn.execute('SELECT * FROM pedidos WHERE id=?', (pedido_id,)).fetchone()
        if not row:
            raise ValidationError('Pedido não encontrado.')
        pedido = dict(row)
        if pedido['status'] not in ABERTOS:
            raise ValidationError(f"Pedido não pode ser concluído (status atual: {pedido['status']}).")
        rows = conn.execute('SELECT * FROM pedido_itens WHERE pedido_id=? ORDER BY id', (pedido_id,)).fetchall()
        expected = {r['id']: dict(r) for r in rows}
        received = [c.get('item_id') for c in confirmacoes]
        if not expected or len(received) != len(set(received)) or set(received) != set(expected):
            raise ValidationError('A confirmação deve incluir todos os itens do pedido uma única vez.')
        target_obra = obra_id or pedido.get('obra_id')
        target_person = funcionario_id or pedido.get('funcionario_id')
        if target_obra and not db._obra_id_valida(conn, target_obra):
            raise ValidationError('Selecione uma obra válida para a entrega.')
        if target_person and not db._funcionario_id_valida(conn, target_person):
            raise ValidationError('Selecione um funcionário ativo para receber a entrega.')
        normalized = []
        for confirmation in confirmacoes:
            entry = expected[confirmation['item_id']]
            status = confirmation.get('status_item')
            if status not in STATUS_ITENS:
                raise StatusInvalidoError('status_item', status, STATUS_ITENS)
            requested = numero(entry['quantidade'], 'Quantidade solicitada', positivo=True)
            raw_quantity = confirmation.get('quantidade_atendida')
            if raw_quantity in (None, ''):
                if status == 'Parcial':
                    raise ValidationError('Informe a quantidade entregue para itens parciais.')
                quantity = requested if status == 'Atendido' else 0
            else:
                try:
                    quantity = parse_numero(raw_quantity)
                except ValueError:
                    raise ValidationError('Quantidade entregue inválida.') from None
            if quantity < 0 or quantity > requested:
                raise ValidationError(f'Quantidade entregue deve ficar entre 0 e {requested:g}.')
            if status == 'Atendido' and quantity != requested:
                raise ValidationError('Item atendido deve ter a quantidade solicitada integralmente.')
            if status == 'Falta' and quantity != 0:
                raise ValidationError('Item marcado como falta deve ter quantidade entregue igual a zero.')
            if status == 'Parcial' and quantity >= requested:
                raise ValidationError('Item parcial deve ter quantidade menor que a solicitada.')
            reason = (confirmation.get('motivo_falta') or '').strip()
            if status != 'Atendido' and not reason:
                raise ValidationError(f"Informe o motivo da pendência de {entry['item_nome']}.")
            external = (confirmation.get('motivo_sem_estoque') or '').strip()
            if quantity and not entry.get('item_id') and len(external) < 5:
                raise ValidationError(f"{entry['item_nome']}: informe a origem/comprovante da entrega avulsa, sem baixa de estoque.")
            if len(reason) > 500 or len(external) > 500:
                raise ValidationError('Motivos devem ter até 500 caracteres.')
            normalized.append((entry, status, quantity, reason, external))
        # A transação segura a escrita desde a releitura do pedido. Qualquer
        # falha desfaz TODAS as baixas e mantém o pedido aberto.
        for entry, status, quantity, reason, external in normalized:
            if quantity and entry.get('item_id'):
                linked = db.get_estoque_item(conn, entry['item_id'])
                if not linked:
                    raise ValidationError(f"{entry['item_nome']} não existe mais no estoque.")
                if not db._obra_id_valida(conn, target_obra):
                    raise ValidationError('Selecione a obra de destino antes de confirmar a entrega.')
                ok, message = db.registrar_saida_estoque(
                    conn, entry['item_id'], quantity, f"Pedido #{pedido_id}", f"Entrega do pedido #{pedido_id}",
                    usuario, commit=False, obra_id=target_obra, funcionario_id=target_person,
                    pedido_id=pedido_id, pedido_item_id=entry['id'])
                if not ok:
                    raise ValidationError(f"{entry['item_nome']}: {message}")
            conn.execute('''UPDATE pedido_itens SET status_item=?,quantidade_atendida=?,
                motivo_falta=?,motivo_sem_estoque=? WHERE id=? AND pedido_id=?''',
                (status, quantity, reason or None, external, entry['id'], pedido_id))
        statuses = [r[1] for r in normalized]
        final = ('Concluído' if all(s == 'Atendido' for s in statuses) else
                 'Não Atendido' if all(s == 'Falta' for s in statuses) else 'Concluído c/ Faltas')
        obra_nome = (db.get_obra(conn, target_obra) or {}).get('nome', pedido['obra']) if target_obra else pedido['obra']
        conn.execute('''UPDATE pedidos SET status=?,data_conclusao=?,baixa_estoque_em=?,
            obra_id=?,obra=?,funcionario_id=? WHERE id=?''',
            (final, hoje_br().isoformat(), agora_br().isoformat(timespec='seconds'),
             target_obra, obra_nome, target_person, pedido_id))
        confirmar_operacao(conn, chave, payload, {'status': final})
    return final


def cancelar(conn, pedido_id):
    with transacao(conn):
        changed = conn.execute("UPDATE pedidos SET status='Cancelado' WHERE id=? AND status IN ('Pendente','Em Separação')", (pedido_id,))
        return changed.rowcount == 1
