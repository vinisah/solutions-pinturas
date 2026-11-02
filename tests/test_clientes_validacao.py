import re
import pytest
import database as db
from exceptions import ValidationError
from tests.forms import form_data


@pytest.mark.parametrize('dados', [{'nome':' '}, {'nome':'a'*201}, {'email':'sem-arroba'},
                                 {'ativo':'qualquer'}, {'observacoes':'x'*3001}])
def test_dados_invalidos_nao_alteram_cadastro(conn, dados):
    cid = db.insert_cliente(conn, {'nome':'Cliente protegido', 'telefone':'45 9999'})
    before = db.get_cliente(conn, cid)
    with pytest.raises(ValidationError):
        db.update_cliente(conn, cid, dados)
    assert db.get_cliente(conn, cid) == before


def test_edicao_parcial_preserva_campos_e_recusa_versao_antiga(conn):
    cid = db.insert_cliente(conn, {'nome':'Cliente', 'telefone':'45 9999'})
    before = db.get_cliente(conn, cid)
    db.update_cliente(conn, cid, {'nome':'Nome atualizado'}, versao=before['versao'])
    after = db.get_cliente(conn, cid)
    assert after['telefone'] == '45 9999' and after['ativo'] == 1
    with pytest.raises(ValidationError):
        db.update_cliente(conn, cid, {'nome':'Edição antiga'}, versao=before['versao'])
    assert db.get_cliente(conn, cid) == after


def test_cadastro_reenviado_e_erro_preservado(client):
    data = form_data(client, '/clientes/novo', {'nome':'Cliente envio único', 'email':'cliente@teste.com'})
    for _ in range(2):
        assert client.post('/clientes/novo', data=data).status_code == 302
    conn = db.get_conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM clientes WHERE nome='Cliente envio único'").fetchone()[0] == 1
        data = form_data(client, '/clientes/novo', {'nome':'Texto preservado', 'email':'inválido'})
        response = client.post('/clientes/novo', data=data)
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert 'Texto preservado' in html and 'e-mail válido' in html
        assert not conn.execute("SELECT 1 FROM clientes WHERE nome='Texto preservado'").fetchone()
    finally:
        conn.close()


def test_formulario_antigo_nao_sobrescreve_e_preserva_desativacao(client):
    conn = db.get_conn()
    try:
        cid = db.insert_cliente(conn, {'nome':'Cliente concorrente'})
        url = f'/clientes/editar/{cid}'
        data = form_data(client, url, {'nome':'Nome digitado', 'email':'invalido'})
        response = client.post(url, data=data)
        html = response.get_data(as_text=True)
        assert 'Nome digitado' in html
        checkbox = re.search(r'<input\b[^>]*id="ativo-check"[^>]*>', html).group()
        assert not re.search(r'\bchecked\b', checkbox)
        db.update_cliente(conn, cid, {'nome':'Mudança mais recente'})
        data['email'] = 'cliente@teste.com'
        response = client.post(url, data=data)
        assert response.status_code == 200
        assert 'Nome digitado' in response.get_data(as_text=True)
        assert db.get_cliente(conn, cid)['nome'] == 'Mudança mais recente'
    finally:
        conn.close()


def test_leitor_nao_recebe_botoes_de_edicao(client_user):
    client, _, _ = client_user
    conn = db.get_conn()
    try:
        cid = db.insert_cliente(conn, {'nome':'Cliente para consulta'})
        conn.execute("UPDATE usuarios SET perm_diario=0,perm_visualizacao=1 WHERE username='comum'")
        conn.commit()
        response = client.get('/clientes')
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert 'Cliente para consulta' in html
        assert 'href="/clientes/novo"' not in html
        assert f'href="/clientes/editar/{cid}"' not in html
        assert client.get(f'/clientes/editar/{cid}').status_code == 302
    finally:
        conn.close()
