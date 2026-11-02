import pytest
import database as db
from tests.forms import post_form
from tests.test_retirada_comprovante_atomico import ferramentas


def test_retirada_sem_relatorios_confirma_sem_acesso_negado(client_user):
    tc, csrf, fid = client_user
    conn = db.get_conn()
    try:
        ferramenta = ferramentas(conn, 1)[0]
    finally:
        conn.close()
    resposta = post_form(tc, '/movimentacoes/nova', data={
        'ferramenta_id': str(ferramenta), 'destino': 'Obra de teste',
        'data': '2026-09-18', 'csrf_token': csrf})
    assert resposta.status_code == 302
    assert resposta.location.startswith('/documento/retirada/')
    html = tc.get(resposta.location).get_data(as_text=True)
    assert 'Retirada registrada' in html
    assert 'Você não tem permissão' not in html
    conn = db.get_conn()
    try:
        mov = conn.execute('SELECT id,responsavel_id FROM movimentacoes WHERE ferramenta_id=?',
                           (ferramenta,)).fetchone()
        assert mov['responsavel_id'] == fid
        assert db.get_documento_retirada(conn, mov['id'])
        assert tc.get(f'/documento/retirada/{mov["id"]}').status_code == 200
        assert tc.get(f'/documento/retirada/{mov["id"]}/pdf').status_code == 200
        assert tc.get('/relatorios').status_code == 302
    finally:
        conn.close()


def apenas_relatorios():
    conn = db.get_conn()
    try:
        conn.execute("UPDATE usuarios SET perm_relatorios=1,perm_visualizacao=0,perm_movimentacoes=0,perm_kits=0,perm_estoque=0 WHERE username='comum'")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize('url,destino', [
    ('/relatorio/kit/999999', '/relatorios'),
    ('/relatorio/kit/999999/pdf', '/relatorios'),
    ('/documento/retirada/999999', '/documentos'),
    ('/documento/retirada/999999/pdf', '/documentos')])
def test_nao_encontrado_volta_a_area_permitida(client_user, url, destino):
    tc, _, _ = client_user
    apenas_relatorios()
    resposta = tc.get(url)
    assert resposta.location.endswith(destino)
    assert tc.get(resposta.location).status_code == 200


def test_relatorio_nao_oferece_link_para_operacao_proibida(client_user, monkeypatch):
    tc, _, _ = client_user
    apenas_relatorios()
    monkeypatch.setattr(db, 'get_relatorio_kit', lambda *a: dict(id=1, itens_json='[]'))
    resposta = tc.get('/relatorio/kit/1')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'href="/kits"' not in html
    assert 'href="/relatorios"' in html
    for grupo in ('<span>Gestão de Operação</span>', '<span>Obras</span>', '<span>Gestão de Funcionários</span>'):
        assert grupo not in html


def test_menu_leitor_segue_permissoes_das_rotas(client_viewer):
    tc, _ = client_viewer
    html = tc.get('/estoque').get_data(as_text=True)
    for url in ('/ferramentas', '/movimentacoes', '/kits', '/pedidos',
                '/estoque/epis', '/estoque/uniformes', '/clientes', '/equipes'):
        assert f'href="{url}"' in html
        assert tc.get(url).status_code == 200
    for url in ('/manutencoes', '/obras', '/funcionarios', '/analise-funcionarios', '/cadastros', '/relatorios'):
        assert f'href="{url}"' not in html
        assert tc.get(url).status_code == 302
