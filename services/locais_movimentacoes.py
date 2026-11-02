"""Consulta de ferramentas em campo. Nunca registra ou presume uma devolução."""
from collections import defaultdict
import re

from .consulta_movimentacoes import corresponde, normalizar
from .familias_ferramentas import familia_exibida


def consultar(conn, filtro=''):
    rows = conn.execute('''SELECT m.*, f.id AS cadastro_id, f.status AS ferramenta_status,
        f.tipo AS tipo_atual, c.familia FROM movimentacoes m
        LEFT JOIN ferramentas f ON f.id=m.ferramenta_id
        LEFT JOIN categorias_ferramenta c ON c.nome=f.tipo
        WHERE m.status='Ativa' ORDER BY m.id DESC''').fetchall()
    ferramentas = defaultdict(list)
    inconsistentes = 0
    for row in rows:
        if row['cadastro_id'] is None or row['ferramenta_status'] != 'Em Uso':
            inconsistentes += 1
            continue
        ferramentas[row['ferramenta_id']].append(dict(row))

    locais, duplicadas = {}, 0
    for ferramenta_id, registros in ferramentas.items():
        destinos = {}
        for registro in registros:
            nome = ' '.join((registro['destino'] or '').split()) or 'Destino não informado'
            destinos[normalizar(nome)] = nome
        if len(registros) > 1:
            duplicadas += 1
        # Uma ferramenta nunca aparece simultaneamente em duas obras por causa
        # de registros legados conflitantes. A revisão continua no fluxo atual.
        if len(destinos) > 1:
            chave, nome = ('conferir', ''), 'Destino a conferir'
        else:
            chave_destino, nome = next(iter(destinos.items()))
            chave = ('local', chave_destino)
        local = locais.setdefault(chave, {'nome': nome, 'grupos': {}, 'total': 0,
            'responsaveis': set(), 'conflitante': len(destinos) > 1, 'encontrado': False})
        atual = registros[0]
        familia = familia_exibida(atual['tipo_atual'], atual['familia'])
        grupo = local['grupos'].setdefault(familia, {'nome': familia, 'itens': []})
        retiradas = []
        for registro in registros:
            responsavel = registro['responsavel_nome'] or 'Responsável não informado'
            local['responsaveis'].add(responsavel)
            retiradas.append({**registro, 'lote_id': registro['lote_id'] or f"single-{registro['id']}"})
        encontrado = any(corresponde(valor, filtro) for valor in [local['nome'], atual['ferramenta_desc'] or '',
            *[r['destino'] or '' for r in registros],
            *[r['responsavel_nome'] or '' for r in registros]])
        local['encontrado'] |= encontrado
        grupo['itens'].append({'id': ferramenta_id, 'nome': atual['ferramenta_desc'],
            'retiradas': retiradas, 'encontrado': bool(filtro) and encontrado,
            'pendente': any(r['nao_devolvida'] for r in registros)})
        local['total'] += 1

    resultado = []
    for local in locais.values():
        if not local['encontrado']:
            continue
        local['grupos'] = sorted(local['grupos'].values(), key=lambda g: normalizar(g['nome']))
        for grupo in local['grupos']:
            grupo['itens'].sort(key=lambda i: (
                tuple((1, int(t)) if t.isdigit() else (0, t)
                      for t in re.split(r'(\d+)', normalizar(i['nome'] or ''))), i['id']))
        local['responsaveis'] = sorted(local['responsaveis'], key=normalizar)
        resultado.append(local)
    resultado.sort(key=lambda local: (-local['total'], normalizar(local['nome'])))
    return {'locais': resultado, 'total': sum(local['total'] for local in resultado),
        'duplicadas': duplicadas, 'inconsistentes': inconsistentes}
