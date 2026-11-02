from tests.forms import post_form
import pytest
import database as db
from exceptions import ValidationError


def ferramenta(conn):
    fid = conn.execute("INSERT INTO ferramentas(tipo,numero_tipo,status) VALUES ('Teste componente',1,'Disponível')").lastrowid
    conn.commit()
    return fid


@pytest.mark.parametrize('campo,valor', [
    ('nome', ''), ('nome', ' '), ('nome', 'x' * 201),
    ('quantidade', '-1'), ('quantidade', '0'), ('quantidade', '1.5'),
    ('quantidade', '1,5'), ('quantidade', ''), ('quantidade', 'nan'),
    ('quantidade', '1000001'), ('status', 'inventado'),
    ('observacoes', 'x' * 1001),
])
def test_criacao_e_edicao_invalidas_nao_alteram_componente(conn, campo, valor):
    fid = ferramenta(conn)
    valido = {'nome': 'Disco', 'quantidade': '2', 'status': 'OK', 'observacoes': 'Original'}
    cid = db.insert_componente(conn, fid, valido)
    antes = db.get_componente(conn, cid)
    with pytest.raises(ValidationError):
        db.insert_componente(conn, fid, {**valido, campo: valor})
    with pytest.raises(ValidationError):
        db.update_componente(conn, cid, {**valido, campo: valor})
    assert db.get_componente(conn, cid) == antes
    assert len(db.get_componentes(conn, fid)) == 1


def test_edicao_parcial_preserva_quantidade_e_observacoes(conn):
    fid = ferramenta(conn)
    cid = db.insert_componente(conn, fid, {'nome': 'Disco', 'quantidade': 4, 'observacoes': 'Reserva'})
    db.update_componente(conn, cid, {'nome': 'Disco de corte'})
    atualizado = db.get_componente(conn, cid)
    assert atualizado['quantidade'] == 4
    assert atualizado['observacoes'] == 'Reserva'


@pytest.mark.parametrize('editar', [False, True])
def test_formulario_preserva_erro_e_aceita_correcao(client, csrf_token, editar):
    conn = db.get_conn()
    fid = ferramenta(conn)
    cid = db.insert_componente(conn, fid, {'nome': 'Original'}) if editar else None
    conn.close()
    url = f'/componentes/editar/{cid}' if editar else f'/ferramentas/{fid}/componentes/novo'
    dados = {'csrf_token': csrf_token, 'nome': 'Disco reserva', 'quantidade': '-2',
             'status': 'Desgastado', 'observacoes': 'Conferir antes do uso'}
    response = post_form(client, url, data=dados)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'value="Disco reserva"' in html
    assert 'value="-2"' in html
    assert 'value="Conferir antes do uso"' in html
    assert '<option selected>Desgastado</option>' in html
    dados['quantidade'] = '2'
    assert post_form(client, url, data=dados).status_code == 302
    conn = db.get_conn()
    itens = db.get_componentes(conn, fid)
    assert len(itens) == 1
    assert itens[0]['nome'] == 'Disco reserva'
    assert itens[0]['quantidade'] == 2
    conn.close()


def test_leitor_consulta_sem_controles_de_alteracao(client_user):
    client, csrf, _ = client_user
    conn = db.get_conn()
    fid = ferramenta(conn)
    cid = db.insert_componente(conn, fid, {'nome': 'Disco visível'})
    conn.close()
    html = client.get(f'/ferramentas/{fid}/componentes').get_data(as_text=True)
    assert 'Disco visível' in html
    assert f'/componentes/editar/{cid}' not in html
    assert f'/ferramentas/{fid}/componentes/novo' not in html
    response = client.post(f'/componentes/editar/{cid}', data={
        'csrf_token': csrf, 'nome': 'Alteração indevida', 'quantidade': '1'})
    assert response.status_code == 302
    conn = db.get_conn()
    assert db.get_componente(conn, cid)['nome'] == 'Disco visível'
    conn.close()
