import pytest
import database as db
from services.kits import corrigir, aprovar
from exceptions import ValidationError
from tests.test_sec_kit import _kit_retirado, _qtd
from tests.forms import form_data, post_form


def preparar(conn):
    eid, _, rid = _kit_retirado(conn)
    db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': 1}], 'Maria')
    return eid, rid, db.get_kit_retirada(conn, rid)['versao']


def test_correcao_preserva_antes_e_nao_credita(conn):
    eid, rid, version = preparar(conn)
    values = [{'item_id': eid, 'qtd_ok': 3}]
    for _ in range(2):
        corrigir(conn, rid, values, 'Admin', 'Contagem física corrigida', version, 'correcao')
    assert _qtd(conn, eid) == 6
    rows = conn.execute("SELECT * FROM kit_historico WHERE retirada_id=? AND acao='Correção'", (rid,)).fetchall()
    assert len(rows) == 1
    import json
    assert json.loads(rows[0]['antes_json'])[0]['qtd_ok'] == 1
    assert json.loads(rows[0]['depois_json'])[0]['qtd_ok'] == 3
    with pytest.raises(ValidationError, match='alterada'):
        aprovar(conn, rid, 'Outro admin', versao=version)
    aprovar(conn, rid, 'Outro admin', versao=version+1)
    assert _qtd(conn, eid) == 9


def test_correcao_exige_motivo_e_estado_pendente(conn):
    eid, rid, version = preparar(conn)
    with pytest.raises(ValidationError):
        corrigir(conn, rid, [{'item_id': eid, 'qtd_ok': 3}], 'Admin', '', version, 'c')
    aprovar(conn, rid, 'Admin')
    with pytest.raises(ValidationError):
        corrigir(conn, rid, [{'item_id': eid, 'qtd_ok': 3}], 'Admin', 'Conferência', version, 'c')
    assert _qtd(conn, eid) == 7


def test_correcao_http_e_historico(client):
    conn = db.get_conn()
    eid, rid, version = preparar(conn)
    url = f'/kits/corrigir/{rid}'
    response = post_form(client, url, data={f'ok_{eid}': '2,5', f'faltou_{eid}': '1,5',
        f'quebrou_{eid}': '0', f'perdeu_{eid}': '0', 'justificativa': 'Recontagem do almoxarifado'})
    assert response.status_code == 302
    assert _qtd(conn, eid) == 6
    html = client.get(f'/kits/retiradas/{rid}').get_data(as_text=True)
    assert 'Recontagem do almoxarifado' in html and '2,50' in html
    assert client.get(f'/kits/aprovar/{rid}').status_code == 200
    conn.close()


def test_correcao_nao_permitida_para_usuario_comum(client_user):
    client, csrf, _ = client_user
    conn = db.get_conn()
    _, rid, _ = preparar(conn)
    before = db.get_kit_retirada(conn, rid)['devolucao']
    client.post(f'/kits/corrigir/{rid}', data={'csrf_token': csrf, 'justificativa': 'Tentativa'})
    assert db.get_kit_retirada(conn, rid)['devolucao'] == before
    conn.close()


def test_aprovacao_aberta_antes_da_correcao_e_recusada(client):
    conn = db.get_conn()
    eid, rid, version = preparar(conn)
    url = f'/kits/aprovar/{rid}'
    old = form_data(client, url)
    corrigir(conn, rid, [{'item_id': eid, 'qtd_ok': 3}], 'Admin', 'Recontagem física', version, 'corrigir')
    response = client.post(url, data=old, follow_redirects=True)
    assert 'foi alterada' in response.get_data(as_text=True)
    assert _qtd(conn, eid) == 6
    assert db.get_kit_retirada(conn, rid)['status'] == 'Aguardando Aprovação'
    assert post_form(client, url).status_code == 302
    assert _qtd(conn, eid) == 9
    conn.close()


def test_correcao_recupera_avulsos_legados_ambiguos(client):
    import json
    conn = db.get_conn()
    _, rid, _ = preparar(conn)
    conn.execute('UPDATE kit_retiradas SET itens_json=?,devolucao_json=? WHERE id=?',
        (json.dumps([{'item_id': None, 'item_nome': 'Balde', 'quantidade': 2},
                     {'item_id': None, 'item_nome': 'Pincel', 'quantidade': 3}]),
         json.dumps([{'item_id': None, 'qtd_ok': 1}]), rid))
    conn.commit()
    data = {'justificativa': 'Conferência dos dois itens avulsos'}
    for ref, qtd in [('avulso_0', '2'), ('avulso_1', '3')]:
        data.update({f'ok_{ref}': qtd, f'faltou_{ref}': '0', f'quebrou_{ref}': '0', f'perdeu_{ref}': '0'})
    assert post_form(client, f'/kits/corrigir/{rid}', data=data).status_code == 302
    items = db.get_kit_retirada(conn, rid)['devolucao']
    assert [(i['item_nome'], i['qtd_ok']) for i in items] == [('Balde', 2), ('Pincel', 3)]
    assert conn.execute("SELECT antes_json FROM kit_historico WHERE retirada_id=? AND acao='Correção'", (rid,)).fetchone()[0] == json.dumps([{'item_id': None, 'qtd_ok': 1}])
    conn.close()
