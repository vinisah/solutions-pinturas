"""Operações de kits com leitura e escrita dentro da mesma transação."""
import json

from brasil import hoje_br, agora_br
from exceptions import ValidationError
from .transacoes import transacao, resultado_anterior, confirmar_operacao
from .estoque import numero


def _identificador(valor, mensagem):
    texto = str(valor).strip()
    if (not texto.isascii() or not texto.isdecimal() or len(texto) > 19
            or not 0 < int(texto) <= 9223372036854775807):
        raise ValidationError(mensagem)
    return int(texto)


def criar(conn, dados, itens, chave=None):
    import database as db
    from .estoque import tipo_item
    nome = str(dados.get('nome') or '').strip()
    codigo = str(dados.get('codigo') or '').strip()
    descricao = str(dados.get('descricao') or '').strip()
    if not nome or len(nome) > 150:
        raise ValidationError('Informe um nome de kit com até 150 caracteres.')
    if len(codigo) > 50 or len(descricao) > 1000:
        raise ValidationError('Código deve ter até 50 caracteres e descrição até 1.000.')
    if not itens or len(itens) > 100:
        raise ValidationError('Selecione de 1 a 100 itens para compor o kit.')
    payload = ['criar_kit', nome, codigo, descricao, itens]
    with transacao(conn):
        previous = resultado_anterior(conn, chave, payload)
        if previous is not None:
            return previous['id']
        if codigo and conn.execute('SELECT 1 FROM kits WHERE lower(trim(codigo))=lower(?)', (codigo,)).fetchone():
            raise ValidationError('Este código já pertence a outro kit. Use um código diferente.')
        prepared, vistos = [], set()
        for item in itens:
            qtd = numero(item.get('quantidade'), 'Quantidade na composição do kit', positivo=True)
            tipo = item.get('tipo')
            if tipo == 'Estoque':
                estoque = db.get_estoque_item(conn, item.get('item_id'))
                if not estoque:
                    raise ValidationError('Um item selecionado não existe mais no estoque. Reabra o cadastro.')
                if tipo_item(estoque) in ('EPI', 'Uniforme'):
                    raise ValidationError('EPI e uniforme exigem entrega individual ao funcionário e não podem entrar em kit.')
                if estoque['id'] in vistos:
                    raise ValidationError('Item repetido na composição. Some as quantidades em uma única linha.')
                vistos.add(estoque['id'])
                prepared.append((tipo, estoque['id'], estoque['produto'], qtd))
            elif tipo == 'Avulso' and not item.get('item_id'):
                label = str(item.get('item_nome') or '').strip()
                if not label or len(label) > 150:
                    raise ValidationError('Informe o nome do item avulso com até 150 caracteres.')
                prepared.append((tipo, None, label, qtd))
            else:
                raise ValidationError('Tipo de item inválido na composição do kit.')
        cur = conn.execute("INSERT INTO kits(codigo,nome,status,descricao) VALUES (?,?,'Disponível',?)",
                           (codigo, nome, descricao))
        kit_id = cur.lastrowid
        conn.executemany('INSERT INTO kit_itens(kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)',
                         [(kit_id, *item) for item in prepared])
        confirmar_operacao(conn, chave, payload, {'id': kit_id})
    return kit_id


def ensure_schema(conn, add_column):
    add_column(conn, 'kit_retiradas', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    add_column(conn, 'kit_retiradas', 'obra_id', 'INTEGER')
    add_column(conn, 'kit_retiradas', 'obra_nome', "TEXT NOT NULL DEFAULT ''")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_kit_retiradas_obra ON kit_retiradas(obra_id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS kit_historico (
        id INTEGER PRIMARY KEY, retirada_id INTEGER NOT NULL, acao TEXT NOT NULL,
        usuario TEXT NOT NULL, justificativa TEXT NOT NULL DEFAULT '',
        antes_json TEXT NOT NULL, depois_json TEXT NOT NULL, criado_em TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_kit_historico ON kit_historico(retirada_id,id)')


def _historico(conn, id_, acao, usuario, antes, depois, justificativa=''):
    conn.execute('''INSERT INTO kit_historico(retirada_id,acao,usuario,justificativa,
        antes_json,depois_json,criado_em) VALUES (?,?,?,?,?,?,?)''',
        (id_, acao, usuario, justificativa, json.dumps(antes, ensure_ascii=False),
         json.dumps(depois, ensure_ascii=False), agora_br().isoformat(timespec='seconds')))


def _versao(retirada, esperada):
    try:
        valid = int(esperada) == retirada['versao']
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValidationError('Esta devolução foi alterada. Reabra a página e confira os valores atuais.')


def corrigir(conn, id_, itens, usuario, justificativa, versao, chave):
    import database as db
    justificativa = (justificativa or '').strip()
    if not 5 <= len(justificativa) <= 500:
        raise ValidationError('Informe uma justificativa de 5 a 500 caracteres.')
    payload = ['corrigir_devolucao', id_, itens, usuario, justificativa, versao]
    with transacao(conn):
        previous = resultado_anterior(conn, chave, payload)
        if previous is not None:
            return
        retirada = db.get_kit_retirada(conn, id_)
        if not retirada or retirada['status'] != 'Aguardando Aprovação':
            raise ValidationError('Somente devoluções pendentes podem ser corrigidas.')
        _versao(retirada, versao)
        novos = conferir_devolucao(retirada, itens)
        _historico(conn, id_, 'Correção', usuario, retirada['devolucao'], novos, justificativa)
        conn.execute('UPDATE kit_retiradas SET devolucao_json=?,versao=versao+1 WHERE id=?',
                     (json.dumps(novos, ensure_ascii=False), id_))
        confirmar_operacao(conn, chave, payload, {'id': id_})


def retirar(conn, kit_id, responsavel_id, responsavel_nome, usuario, obra_id=None,
            *, commit=True, permitir_faltas=True):
    import database as db
    with transacao(conn, commit=commit):
        obra_nome = ''
        if obra_id not in (None, ''):
            obra_id = _identificador(obra_id, 'Selecione uma obra válida para a retirada do kit.')
            obra = db.get_obra(conn, obra_id)
            if not obra:
                raise ValidationError('A obra selecionada não existe mais. Confira a retirada do kit.')
            obra_nome = obra['nome']
        else:
            obra_id = None
        kit_id = _identificador(kit_id, 'Selecione um kit válido.')
        kit = db.get_kit(conn, kit_id)
        if not kit:
            raise ValidationError('Kit não encontrado.')
        itens = db.get_kit_itens(conn, kit_id)
        if not itens:
            raise ValidationError(f"O kit {kit['nome']} está sem itens.")
        rid = conn.execute('''INSERT INTO kit_retiradas
            (kit_id,kit_nome,responsavel_id,responsavel_nome,retirado_por,data_saida,status,itens_json,faltou_estoque_json,obra_id,obra_nome)
            VALUES (?,?,?,?,?,?,'Em Campo','[]','[]',?,?)''',
            (kit_id, kit['nome'], responsavel_id or None, responsavel_nome or '', usuario,
             hoje_br().isoformat(), obra_id, obra_nome)).lastrowid
        saiu, faltou = [], []
        for item in itens:
            qtd = numero(item.get('quantidade'), 'Quantidade na composição do kit', positivo=True)
            if item.get('tipo') == 'Estoque':
                linked = db.get_estoque_item(conn, item.get('item_id'))
                if not linked:
                    raise ValidationError('A composição do kit contém um item de estoque excluído. Corrija o cadastro.')
                ok, message = db.registrar_saida_estoque(
                    conn, linked['id'], qtd, 'Kit Locação', f"Retirada kit {kit['nome']}",
                    usuario, commit=False, obra_id=obra_id, funcionario_id=responsavel_id, kit_retirada_id=rid)
                if not ok:
                    if not permitir_faltas:
                        raise ValidationError(f"{kit['nome']}. {linked['produto']}: {message}")
                    faltou.append({'item_nome': linked['produto'], 'quantidade': qtd, 'motivo': message})
                    continue
                saiu.append({'item_id': linked['id'], 'item_nome': linked['produto'], 'quantidade': qtd})
            else:
                saiu.append({'item_id': None, 'item_nome': item.get('item_nome', ''), 'quantidade': qtd})
        if not saiu:
            raise ValidationError(f"Nenhum item disponível no kit {kit['nome']}. Nada foi retirado.")
        conn.execute('UPDATE kit_retiradas SET itens_json=?,faltou_estoque_json=? WHERE id=?',
                     (json.dumps(saiu, ensure_ascii=False), json.dumps(faltou, ensure_ascii=False), rid))
        _historico(conn, rid, 'Retirada', usuario, [], {'itens': saiu, 'faltas': faltou,
                                                      'obra_id': obra_id, 'obra_nome': obra_nome})
        return rid, faltou


def retirar_lote(conn, selecao, responsavel_id, obra_id, usuario, chave, permitir_faltas=False):
    import database as db
    if not selecao or len(selecao) > 50:
        raise ValidationError('Selecione de 1 a 50 kits por vez.')
    normalized = []
    for raw_id, raw_qtd in selecao:
        kit_id = _identificador(raw_id, 'Selecione um kit válido.')
        qtd = numero(raw_qtd, 'Quantidade de kits', positivo=True)
        if qtd != int(qtd) or qtd > 100:
            raise ValidationError('Quantidade de kits deve ser inteira, de 1 a 100.')
        normalized.append((kit_id, int(qtd)))
    if len({i for i, _ in normalized}) != len(normalized):
        raise ValidationError('O mesmo kit aparece mais de uma vez. Confira a seleção.')
    if sum(q for _, q in normalized) > 100:
        raise ValidationError('Retire no máximo 100 unidades de kits por operação.')
    payload = ['retirar_kits', normalized, responsavel_id, obra_id, usuario, permitir_faltas]
    responsavel_validado = _identificador(responsavel_id, 'Selecione um responsável ativo.')
    obra_validada = _identificador(obra_id, 'Selecione a obra da retirada.')
    with transacao(conn):
        previous = resultado_anterior(conn, chave, payload)
        if previous is not None:
            return previous
        responsavel_id, obra_id = responsavel_validado, obra_validada
        if not db._funcionario_id_valida(conn, responsavel_id):
            raise ValidationError('Selecione um responsável ativo.')
        if not db._obra_id_valida(conn, obra_id):
            raise ValidationError('Selecione a obra da retirada.')
        pessoa = db.get_funcionario(conn, responsavel_id)
        result = {'retiradas': [], 'faltas': []}
        for kit_id, qtd in normalized:
            for _ in range(qtd):
                rid, faltas = retirar(conn, kit_id, responsavel_id, pessoa['nome'], usuario, obra_id,
                                     commit=False, permitir_faltas=permitir_faltas)
                result['retiradas'].append(rid)
                result['faltas'].extend(faltas)
        confirmar_operacao(conn, chave, payload, result)
    return result


def conferir_devolucao(retirada, itens):
    import database as db
    originais = db._agrupa_itens_por_id(retirada.get('itens', []))
    expected = {i.get('item_ref', i.get('item_id')): i for i in originais}
    avulsos = [key for key, item in expected.items() if item.get('item_id') is None]
    result, vistos = [], set()
    for item in itens or []:
        key = item.get('item_ref', item.get('item_id'))
        if key is None and len(avulsos) == 1:
            key = avulsos[0]  # Compatibilidade com devoluções antigas de um único avulso.
        if key not in expected:
            raise ValidationError('Item devolvido não pertence a esta retirada ou está sem identificação.')
        if key in vistos:
            continue  # Linhas legadas duplicadas de um mesmo item de estoque.
        vistos.add(key)
        original = expected[key]
        quantities = {}
        for field in ('qtd_ok', 'qtd_faltou', 'qtd_quebrou', 'qtd_perdeu'):
            value = item.get(field)
            quantities[field] = numero(0 if value in (None, '') else value, 'Quantidade de devolução')
        saiu = numero(original['quantidade'], 'Quantidade retirada')
        total = round(sum(quantities.values()), 8)
        if total > saiu + 1e-8:
            raise ValidationError('Devolução soma mais que a quantidade que saiu.')
        quantities['qtd_faltou'] = round(quantities['qtd_faltou'] + max(0, saiu-total), 8)
        result.append({'item_id': original.get('item_id'), 'item_ref': key,
                       'item_nome': original.get('item_nome', ''), 'qtd_saiu': saiu,
                       'obs': str(item.get('obs') or '')[:500], **quantities})
    if vistos != set(expected):
        raise ValidationError('Confira a devolução de todos os itens antes de confirmar.')
    return result


def devolver(conn, retirada_id, itens, usuario, *, aprovado=False, aprovado_por=None):
    import database as db
    with transacao(conn):
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada:
            raise ValidationError('Retirada não encontrada.')
        if retirada['status'] != 'Em Campo':
            raise ValidationError('Retirada não está mais disponível para devolução direta.')
        itens = db._sanitiza_devolucao_kit(retirada, itens)
        status = 'Devolvido' if aprovado else 'Aguardando Aprovação'
        conn.execute('''UPDATE kit_retiradas SET status=?, devolucao_json=?,
            devolvido_por=?, data_devolucao=?, aprovado_por=?,versao=versao+1 WHERE id=?''',
            (status, json.dumps(itens, ensure_ascii=False), usuario,
             hoje_br().isoformat() if aprovado else None,
             (aprovado_por or usuario) if aprovado else None, retirada_id))
        _historico(conn, retirada_id, 'Devolução aprovada' if aprovado else 'Devolução informada',
                   usuario, retirada.get('devolucao', []), itens)
        if aprovado:
            db._reentra_estoque_devolucao(conn, retirada, itens, usuario)
    return status


def aprovar(conn, retirada_id, usuario, versao=None):
    import database as db
    with transacao(conn):
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada or retirada['status'] != 'Aguardando Aprovação':
            raise ValidationError('Esta retirada não está aguardando aprovação.')
        if versao is not None:
            _versao(retirada, versao)
        itens = db._sanitiza_devolucao_kit(retirada, retirada.get('devolucao', []))
        db._reentra_estoque_devolucao(conn, retirada, itens,
                                   retirada.get('devolvido_por') or usuario)
        conn.execute('''UPDATE kit_retiradas SET status='Devolvido', data_devolucao=?,
            aprovado_por=?, devolucao_json=?,versao=versao+1 WHERE id=?''',
            (hoje_br().isoformat(), usuario, json.dumps(itens, ensure_ascii=False), retirada_id))
        _historico(conn, retirada_id, 'Aprovação', usuario, retirada['devolucao'], itens)
    return 'Devolvido'
