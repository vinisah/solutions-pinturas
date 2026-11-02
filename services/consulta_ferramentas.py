"""Consulta da lista por família, sem modificar cadastros ou seus estados."""
from collections import Counter

import database as db
from .consulta_movimentacoes import normalizar
from .familias_ferramentas import catalogo, familia_exibida


def listar(conn, filtro='', status='', selecionada=None, pode_editar=False):
    ferramentas = db.get_ferramentas(conn)
    familias = {r['nome']: familia_exibida(r['nome'], r['familia']) for r in catalogo(conn)}
    busca = normalizar(filtro.strip())
    grupos = {}
    for item in ferramentas:
        familia = familias.get(item['tipo'], familia_exibida(item['tipo']))
        grupo = grupos.setdefault(familia, {'nome': familia, 'total': 0, 'itens': []})
        grupo['total'] += 1
        texto = ' '.join(str(item.get(k) or '') for k in
                         ('label', 'tipo', 'marca', 'local', 'responsavel_nome', 'observacoes'))
        if (not status or item['status'] == status) and busca in normalizar(texto + ' ' + familia):
            grupo['itens'].append(item)
    grupos = sorted((g for g in grupos.values() if g['itens']), key=lambda g: normalizar(g['nome']))
    for indice, grupo in enumerate(grupos):
        grupo['indice'] = indice
        grupo['itens'].sort(key=lambda f: (normalizar(f['tipo']), f['numero_tipo'], f['id']))
    items = [f for g in grupos for f in g['itens']]
    item = next((f for f in items if f['id'] == selecionada), None) if selecionada is not None else next(iter(items), None)
    detalhe = None
    if item:
        manutencoes = [dict(r) for r in conn.execute(
            "SELECT * FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção' ORDER BY id DESC", (item['id'],))] if pode_editar else []
        evento = conn.execute("SELECT motivo FROM ferramenta_pecas_eventos WHERE ferramenta_ref_id=? "
                              "AND acao='Destinada para peças' ORDER BY id DESC LIMIT 1", (item['id'],)).fetchone() if item['status'] == 'Para peças' else None
        detalhe = {'item': item, 'manutencoes': manutencoes, 'motivo_pecas': evento['motivo'] if evento else '',
                   'historico': db.get_ferramenta_historico(conn, item['id'], 30) if pode_editar else []}
    return {'items': items, 'grupos': grupos, 'total': len(ferramentas),
            'total_categorias': len(set(familias.get(f['tipo'], familia_exibida(f['tipo'])) for f in ferramentas)),
            'contagens': Counter(f['status'] for f in ferramentas), 'detalhe': detalhe,
            'selecao_explicita': selecionada is not None}
