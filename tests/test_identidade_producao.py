import pytest


@pytest.mark.parametrize('path', ['/login', '/registro'])
def test_acesso_com_marca_de_producao(client_anon, path):
    response = client_anon.get(path)
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert 'Solutions Pinturas' in text
    assert 'Projeto autonomo' not in text
    assert 'instalação independente' not in text.lower()
    assert 'css/design.css' in text


@pytest.mark.parametrize('path', ['/', '/setup', '/estoque'])
def test_telas_autenticadas_com_melhorias_e_marca(client, path):
    response = client.get(path, follow_redirects=True)
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert 'Solutions Pinturas' in text
    assert 'Projeto autonomo' not in text
    assert 'instalação independente' not in text.lower()
    assert 'css/design.css' in text
