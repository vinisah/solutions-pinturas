"""Regressões de envio entre módulos e das dependências apresentadas na tela."""
from html.parser import HTMLParser
import pytest
import database as db
from permissoes import TODAS, concessoes, normalizar
from tests.forms import form_data


class Campos(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.permissions = {}
        self.panels = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'data-permission' in a:
            self.permissions[a['data-permission']] = a
        if 'data-panel' in a:
            self.panels.append(a)


def usuario(conn, role='user'):
    fid = conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Pessoa fictícia do painel','Ativo')").lastrowid
    conn.commit()
    uid = db.insert_usuario(conn, {
        'nome':'Pessoa do painel', 'username':'teste_painel', 'senha':'TestePainelSeguro@79',
        'role':role, 'ativo':1, 'funcionario_id':fid, 'modelo_permissoes':'1',
        'acesso_movimentacoes.terceiros':'1', 'acesso_estoque.ajustar':'1',
        'acesso_pedidos.atender':'1', 'acesso_manutencoes.reavaliar':'1'})
    return uid, fid


def test_formulario_completo_sem_javascript_e_dependencias_do_servidor(client):
    response = client.get('/setup/usuarios/novo')
    assert response.status_code == 200
    campos = Campos(response.get_data(as_text=True))
    assert set(campos.permissions) == TODAS
    assert len(campos.panels) == 11
    assert all('hidden' not in panel for panel in campos.panels)
    for permission, attrs in campos.permissions.items():
        assert set(attrs['data-inclui'].split()) == normalizar([permission]) - {permission}
        assert 'disabled' not in attrs
        assert attrs['aria-label'] and attrs['aria-describedby']


@pytest.mark.parametrize('role', ['user', 'admin'])
def test_envio_de_modulos_recolhidos_e_dependencias_preserva_acessos(client, conn, role):
    uid, fid = usuario(conn, role)
    url = f'/setup/usuarios/editar/{uid}'
    before = db.get_usuario_id(conn, uid)
    credentials = tuple(conn.execute('SELECT senha_hash,salt FROM usuarios WHERE id=?', (uid,)).fetchone())
    campos = Campos(client.get(url).get_data(as_text=True))
    selected = {p for p, a in campos.permissions.items() if 'checked' in a}
    included = set().union(*(set(campos.permissions[p]['data-inclui'].split()) for p in selected))
    # Controles desabilitados por dependência não são enviados pelo navegador.
    # Todos os módulos recolhidos continuam contribuindo para o mesmo formulário.
    payload = form_data(client, url, {
        'nome':before['nome'], 'role':role, 'ativo':'1', 'funcionario_id':str(fid),
        'modelo_permissoes':'1', 'senha':'',
        **{'acesso_'+p:'1' for p in selected - included}})
    response = client.post(url, data=payload)
    assert response.status_code == 302
    after = db.get_usuario_id(conn, uid)
    assert concessoes(after) == concessoes(before)
    assert after['role'] == role
    assert after['funcionario_id'] == before['funcionario_id']
    assert tuple(conn.execute('SELECT senha_hash,salt FROM usuarios WHERE id=?', (uid,)).fetchone()) == credentials


def test_erro_de_validacao_preserva_escolhas_em_modulos_diferentes(client, conn):
    uid, fid = usuario(conn)
    url = f'/setup/usuarios/editar/{uid}'
    before = concessoes(db.get_usuario_id(conn, uid))
    chosen = {'estoque.financeiro', 'pedidos.operar', 'diario.aprovar'}
    payload = form_data(client, url, {
        'nome':'', 'role':'user', 'ativo':'1', 'funcionario_id':str(fid),
        'modelo_permissoes':'1', 'senha':'', **{'acesso_'+p:'1' for p in chosen}})
    response = client.post(url, data=payload)
    assert response.status_code == 200
    campos = Campos(response.get_data(as_text=True))
    assert {p for p, a in campos.permissions.items() if 'checked' in a} == normalizar(chosen)
    assert concessoes(db.get_usuario_id(conn, uid)) == before
