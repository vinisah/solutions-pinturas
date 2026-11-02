"""Busca de ferramentas sem esconder retiradas antigas ou cortar lotes."""
import pytest
import database as db
from routes.movimentacoes import _filtrar_lotes_por_ferramenta


@pytest.mark.parametrize('consulta,esperado', [
    ('furadeira 1', True), ('FURADEIRA', True), ('furad 1', True),
    ('furadeira 12', False), ('  ', True), ('escada', False),
    ("' OR 1=1 --", False),
])
def test_busca_nome_numero_e_item_ativo(consulta, esperado):
    lote = {'itens': [
        {'ferramenta_desc': 'Furadéira 1', 'status': 'Ativa'},
        {'ferramenta_desc': 'Escada 8', 'status': 'Concluída'},
    ]}
    resultado = _filtrar_lotes_por_ferramenta([lote], consulta, 'Ativa')
    assert bool(resultado) is esperado
    if resultado:
        assert resultado[0] is lote
        assert len(resultado[0]['itens']) == 2


def test_tela_busca_todo_historico_e_preserva_filtro(client):
    conn = db.get_conn()
    conn.execute('DELETE FROM documentos_retirada')
    conn.execute('DELETE FROM movimentacoes')
    registros = [('Furadéira 1', 'Ativa', 'antigo')]
    registros += [(f'Histórico {n}', 'Concluída', f'historico-{n}') for n in range(501)]
    registros += [('Furadeira 12', 'Ativa', 'recente'),
                  ('Escada 8', 'Concluída', 'antigo'),
                  ('Corrigida 9', 'Corrigida', 'antigo')]
    conn.executemany(
        "INSERT INTO movimentacoes (ferramenta_desc,status,lote_id,origem,destino,data) "
        "VALUES (?,?,?,'Depósito','Obra teste','2026-09-16')", registros)
    conn.commit()
    antigos = db.get_lotes(conn, status='Ativa', limit=None)
    lote = next(l for l in antigos if l['lote_id'] == 'antigo')
    assert lote['total'] == 2 and lote['em_campo'] == 1
    conn.close()

    for status in (None, '', 'Todas', 'invalido'):
        query = {} if status is None else {'status': status}
        response = client.get('/movimentacoes', query_string={**(query), 'visao': 'retiradas'})
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert '>Todas</a>' not in html
        assert 'tab-btn active">Ativas' in html
        assert '<option value="Furadéira 1">' in html
        assert 'Histórico 500' not in html

    response = client.get('/movimentacoes', query_string={**({'filtro': 'furadeira 1'}), 'visao': 'retiradas'})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert '<span style="font-weight:600">Furadéira 1</span>' in html
    assert '<span style="font-weight:600">Furadeira 12</span>' not in html
    assert '>1 em campo</span>' in html and '1/2 em campo' not in html
    assert 'Escada 8' not in html
    assert 'aria-label="Limpar busca"' in html

    response = client.get('/movimentacoes', query_string={**({'filtro': 'Escada 8'}), 'visao': 'retiradas'})
    assert 'Nenhuma movimentação ativa encontrada' in response.get_data(as_text=True)
    response = client.get('/movimentacoes', query_string={**({'status': 'Concluída', 'filtro': 'Histórico 500'}), 'visao': 'retiradas'})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'tab-btn active">Concluídas' in html
    assert '<span style="font-weight:600">Histórico 500</span>' in html
    assert '<span style="font-weight:600">Furadéira 1</span>' not in html
