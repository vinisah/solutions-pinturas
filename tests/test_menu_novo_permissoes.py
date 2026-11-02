import re
import pytest
import database as db
from tests.test_permissoes_granulares import login_perfil


def links_novos(html):
    bloco = re.search(r'<div id="novo-panel".*?</div>\s*(.*?)</div>', html, re.S)
    return re.findall(r'href="([^"]+)"', bloco.group(1)) if bloco else []


def test_leitor_sem_menu_de_criacao(client_viewer):
    tc, _ = client_viewer
    html = tc.get('/').get_data(as_text=True)
    assert 'id="novo-btn"' not in html
    assert not links_novos(html)


@pytest.mark.parametrize('permissao,esperados', [
    ('estoque', ['/pedidos/novo', '/estoque/novo']),
    ('kits', []),
    ('cadastros', ['/cadastros/kits/novo']),
])
def test_menu_so_oferece_cadastros_autorizados(client_user, permissao, esperados):
    tc, _, _ = client_user
    conn = db.get_conn()
    try:
        for nome in ('estoque','kits','cadastros','ferramentas','movimentacoes','obras','funcionarios','visualizacao'):
            conn.execute(f"UPDATE usuarios SET perm_{nome}=? WHERE username='comum'", (int(nome == permissao),))
        conn.commit()
    finally:
        conn.close()
    html = tc.get('/').get_data(as_text=True)
    assert links_novos(html) == esperados
    for url in esperados:
        assert tc.get(url).status_code == 200


def test_admin_todos_os_atalhos_abrem(client):
    urls = links_novos(client.get('/').get_data(as_text=True))
    assert len(urls) == 7
    assert '/cadastros/kits/novo' in urls
    for url in urls:
        assert client.get(url).status_code == 200


@pytest.mark.parametrize('grants,documentos', [([],False),(['movimentacoes.ver'],False),(['relatorios.ver'],True)])
def test_menu_sistema_respeita_acesso_de_documentos_e_lixeira(login_perfil, grants, documentos):
    tc, _, _ = login_perfil(grants)
    html = tc.get('/').get_data(as_text=True)
    nav = html.split('id="sbNav">', 1)[1].split('</nav>', 1)[0]
    assert ('href="/documentos"' in nav) is documentos
    assert 'href="/admin/lixeira"' not in nav
    assert tc.get('/documentos').status_code == (200 if documentos else 302)
    assert tc.get('/admin/lixeira').status_code == 302


@pytest.mark.parametrize('url,label', [('/documentos','Documentos'),('/admin/lixeira','Lixeira'),('/relatorios','Relatórios')])
def test_admin_sistema_tem_atalhos_independentes_e_destino_ativo(client,url,label):
    response = client.get(url)
    assert response.status_code == 200
    nav = response.get_data(as_text=True).split('id="sbNav">',1)[1].split('</nav>',1)[0]
    for dest in ('/relatorios','/documentos','/setup','/admin/lixeira'):
        assert f'href="{dest}"' in nav
    active = re.findall(r'<a href="([^"]+)" class="sb-link active">.*?</a>',nav,re.S)
    assert active == [url]
