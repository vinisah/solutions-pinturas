from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import database as db
from exceptions import ValidationError
from tests.test_sec_kit import _kit_retirado, _qtd


def test_segunda_devolucao_nao_sobrescreve_pendente(conn):
    eid, _, rid = _kit_retirado(conn)
    db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': 3}], 'Primeiro')
    with pytest.raises(ValidationError):
        db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': 4}], 'Segundo')
    saved = db.get_kit_retirada(conn, rid)
    assert saved['devolvido_por'] == 'Primeiro'
    assert saved['devolucao'][0]['qtd_ok'] == 3
    assert _qtd(conn, eid) == 6


@pytest.mark.parametrize('quantity', ['abc', 'NaN', 'Infinity', '-1'])
def test_devolucao_invalida_nao_vira_zero(conn, quantity):
    eid, _, rid = _kit_retirado(conn)
    with pytest.raises(ValidationError):
        db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': quantity}], 'Maria', aprovado=True)
    assert _qtd(conn, eid) == 6
    assert db.get_kit_retirada(conn, rid)['status'] == 'Em Campo'


def test_aprovacoes_simultaneas_creditam_uma_vez(conn):
    eid, _, rid = _kit_retirado(conn)
    db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': '3,5'}], 'Maria')
    barrier = Barrier(2)
    def approve():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            try:
                db.aprovar_devolucao_kit(connection, rid, 'Admin')
                return True
            except ValidationError:
                return False
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: approve(), range(2))) == [False, True]
    assert _qtd(conn, eid) == 9.5


def test_erro_http_preserva_quantidade_e_observacao(client):
    from tests.forms import post_form
    conn = db.get_conn()
    eid, _, rid = _kit_retirado(conn)
    response = post_form(client, f'/kits/devolver/{rid}', data={
        f'ok_{eid}': 'inválido', f'obs_{eid}': 'Conferência física'})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'value="inválido"' in html and 'value="Conferência física"' in html
    assert db.get_kit_retirada(conn, rid)['status'] == 'Em Campo'
    conn.close()


def test_avulsos_distintos_preservam_quantidades_e_perdas():
    from services.kits import conferir_devolucao
    retirada = {'itens': [{'item_id': None, 'item_nome': 'Pincel', 'quantidade': 2},
                          {'item_id': None, 'item_nome': 'Balde', 'quantidade': 3}]}
    result = conferir_devolucao(retirada, [
        {'item_id': None, 'item_ref': 'avulso_0', 'qtd_ok': 1},
        {'item_id': None, 'item_ref': 'avulso_1', 'qtd_ok': 3}])
    assert [(i['item_nome'], i['qtd_ok'], i['qtd_faltou']) for i in result] == [('Pincel', 1, 1), ('Balde', 3, 0)]
    with pytest.raises(ValidationError):
        conferir_devolucao(retirada, [{'item_id': None, 'qtd_ok': 3}])


def test_item_omitido_impede_finalizacao(conn):
    _, _, rid = _kit_retirado(conn)
    with pytest.raises(ValidationError, match='todos os itens'):
        db.registrar_devolucao_kit(conn, rid, [], 'Admin', aprovado=True)
    assert db.get_kit_retirada(conn, rid)['status'] == 'Em Campo'


def test_tela_avulsos_tem_campos_independentes(client):
    import json
    conn = db.get_conn()
    _, _, rid = _kit_retirado(conn)
    items = [{'item_id': None, 'item_nome': 'Pincel', 'quantidade': 2},
             {'item_id': None, 'item_nome': 'Balde', 'quantidade': 3}]
    conn.execute('UPDATE kit_retiradas SET itens_json=? WHERE id=?', (json.dumps(items), rid))
    conn.commit()
    html = client.get(f'/kits/devolver/{rid}').get_data(as_text=True)
    assert 'name="ok_avulso_0"' in html and 'name="ok_avulso_1"' in html
    from tests.forms import post_form
    response = post_form(client, f'/kits/devolver/{rid}', data={'ok_avulso_0': '1', 'ok_avulso_1': '3'})
    assert response.status_code == 302
    result = db.get_kit_retirada(conn, rid)['devolucao']
    assert [(i['qtd_ok'], i['qtd_faltou']) for i in result] == [(1, 1), (3, 0)]
    conn.close()


def test_aprovacao_legada_de_avulso_mostra_quantidade_real(client):
    import json
    conn = db.get_conn()
    _, _, rid = _kit_retirado(conn)
    conn.execute('''UPDATE kit_retiradas SET status='Aguardando Aprovação', itens_json=?, devolucao_json=? WHERE id=?''',
                 (json.dumps([{'item_id': None, 'item_nome': 'Avulso', 'quantidade': 4}]),
                  json.dumps([{'item_id': None, 'qtd_ok': 1, 'qtd_faltou': 3}]), rid))
    conn.commit()
    response = client.get(f'/kits/aprovar/{rid}')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert '<td>1,00</td>' in html and '<td>3,00</td>' in html
    conn.close()
