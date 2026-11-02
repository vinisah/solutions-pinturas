import database as db
from tests.test_relatorios_permissoes_fluxo import apenas_relatorios

def test_relatorios_nao_expoe_preco_no_historico(client_user):
    tc, _, _ = client_user
    apenas_relatorios()
    conn = db.get_conn()
    try:
        eid = db.insert_estoque(conn, {'produto':'Auditoria financeira da central', 'quantidade':2, 'preco_unit':'123,45'})
        db.update_estoque(conn, eid, {'preco_unit':'678,91'}, usuario='Administrador fictício')
    finally:
        conn.close()
    resposta = tc.get('/relatorios')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'Auditoria financeira da central' in html
    assert '123.45' not in html and '678.91' not in html
