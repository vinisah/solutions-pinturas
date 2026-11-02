import pytest
import database as db
from exceptions import ValidationError
from tests.forms import form_data


def material(conn):
    return db.insert_estoque(conn, {'produto': 'Material para kit', 'quantidade': 10})


@pytest.mark.parametrize('quantidade', [0, -1, 'abc', 'nan', 'inf'])
def test_cadastro_rejeita_quantidade_sem_gravar_kit(conn, quantidade):
    eid = material(conn)
    with pytest.raises(ValidationError):
        db.insert_kit(conn, {'nome': 'Cadastro inválido'}, [{'tipo': 'Estoque', 'item_id': eid, 'quantidade': quantidade}])
    assert not conn.execute("SELECT 1 FROM kits WHERE nome='Cadastro inválido'").fetchone()


def test_item_inexistente_e_kit_vazio_nao_persistem(conn):
    for itens in ([], [{'tipo': 'Estoque', 'item_id': 999999, 'quantidade': 1}]):
        with pytest.raises(ValidationError):
            db.insert_kit(conn, {'nome': 'Inválido'}, itens)
    assert not conn.execute("SELECT 1 FROM kits WHERE nome='Inválido'").fetchone()


def test_fracao_codigo_duplicado_e_reenvio(conn):
    eid = material(conn)
    itens = [{'tipo': 'Estoque', 'item_id': eid, 'quantidade': '1,5', 'item_nome': 'Nome incorreto'}]
    first = db.insert_kit(conn, {'nome': 'Kit fracionado', 'codigo': 'FRAC'}, itens, chave='criar')
    assert db.insert_kit(conn, {'nome': 'Kit fracionado', 'codigo': 'FRAC'}, itens, chave='criar') == first
    saved = db.get_kit(conn, first)['itens'][0]
    assert saved['quantidade'] == 1.5 and saved['item_nome'] == 'Material para kit'
    with pytest.raises(ValidationError, match='código'):
        db.insert_kit(conn, {'nome': 'Outro', 'codigo': ' frac '}, itens)


def test_formulario_erro_preserva_campos(client):
    conn = db.get_conn()
    eid = material(conn)
    values = form_data(client, '/cadastros/kits/novo', {'nome': 'Kit preservado', 'codigo': 'PRES', f'estoque_{eid}': '-1'})
    response = client.post('/cadastros/kits/novo', data=values)
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and 'value="Kit preservado"' in html and 'value="-1"' in html
    values[f'estoque_{eid}'] = '1,5'
    assert client.post('/cadastros/kits/novo', data=values).status_code == 302
    assert client.post('/cadastros/kits/novo', data=values).status_code == 302
    assert conn.execute("SELECT COUNT(*) FROM kits WHERE codigo='PRES'").fetchone()[0] == 1
    conn.close()
