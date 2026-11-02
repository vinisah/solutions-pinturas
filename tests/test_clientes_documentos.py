import pytest
import database as db
from exceptions import ValidationError
from services.documentos_brasileiros import normalizar_documento, documento_a_conferir
from tests.forms import form_data


@pytest.mark.parametrize('valor,esperado', [
    ('10000098744', '100.000.987-44'), ('100.000.987-44', '100.000.987-44'),
    ('60602224000103', '60.602.224/0001-03'), ('60.602.224/0001-03', '60.602.224/0001-03'),
    ('12abc34501de35', '12.ABC.345/01DE-35'), ('12.ABC.345/01DE-35', '12.ABC.345/01DE-35'),
    ('', ''), (None, ''), ('  ', ''),
])
def test_documentos_brasileiros_validos(valor, esperado):
    assert normalizar_documento(valor) == esperado
    assert not documento_a_conferir(valor)


@pytest.mark.parametrize('valor', [
    '111.111.111-11', '00000000000', '00000000000000', '99999999999',
    '10000098734', '10000098743', '60602224000113', '60602224000104',
    '12ABC34501DE25', '12ABC34501DE36', '12ABC34501DE3A',
    '１０００００９８７４４', '١٠٠٠٠٠٩٨٧٤٤', '12ABC34501DÉ35',
    '100.000987-44', '100 000 987 44', 'CPF 100.000.987-44',
    '12.ABC.345/01DE35', '12ABC34501DE-35', 'x' * 31,
])
def test_documento_invalido_nao_e_corrigido_silenciosamente(valor):
    with pytest.raises(ValidationError, match='CPF ou CNPJ válido'):
        normalizar_documento(valor)
    assert documento_a_conferir(valor)


def test_cadastro_com_documento_invalido_nao_grava_e_preserva_formulario(client):
    data = form_data(client, '/clientes/novo', {
        'nome': 'Cliente teste CPF', 'cnpj_cpf': '111.111.111-11', 'telefone': '11 99999-9999',
    })
    resposta = client.post('/clientes/novo', data=data)
    html = resposta.get_data(as_text=True)
    assert resposta.status_code == 200
    assert 'CPF ou CNPJ válido' in html
    assert 'Cliente teste CPF' in html and '111.111.111-11' in html and '11 99999-9999' in html
    conn = db.get_conn()
    try:
        assert not conn.execute("SELECT 1 FROM clientes WHERE nome='Cliente teste CPF'").fetchone()
        data['cnpj_cpf'] = '12abc34501de35'
        assert client.post('/clientes/novo', data=data).status_code == 302
        for _ in range(2):
            assert client.post('/clientes/novo', data=data).status_code == 302
        rows = conn.execute("SELECT cnpj_cpf FROM clientes WHERE nome='Cliente teste CPF'").fetchall()
        assert [r[0] for r in rows] == ['12.ABC.345/01DE-35']
    finally:
        conn.close()


def test_documento_legado_pode_ser_preservado_corrigido_e_removido(client):
    conn = db.get_conn()
    try:
        cid = db.insert_cliente(conn, {'nome': 'Cliente com documento antigo'})
        conn.execute('UPDATE clientes SET cnpj_cpf=? WHERE id=?', ('111.111.111-11', cid))
        conn.commit()
        url = f'/clientes/editar/{cid}'
        assert 'Documento a conferir' in client.get(url).get_data(as_text=True)
        assert 'Documento a conferir' in client.get('/clientes').get_data(as_text=True)
        data = form_data(client, url, {'nome': 'Nome atualizado', 'cnpj_cpf': '111.111.111-11', 'ativo': '1'})
        assert client.post(url, data=data).status_code == 302
        assert db.get_cliente(conn, cid)['cnpj_cpf'] == '111.111.111-11'
        data = form_data(client, url, {'nome': 'Nome atualizado', 'cnpj_cpf': '111.111.111-12', 'ativo': '1'})
        assert client.post(url, data=data).status_code == 200
        assert db.get_cliente(conn, cid)['cnpj_cpf'] == '111.111.111-11'
        data['cnpj_cpf'] = '10000098744'
        assert client.post(url, data=data).status_code == 302
        assert db.get_cliente(conn, cid)['cnpj_cpf'] == '100.000.987-44'
        assert 'Documento a conferir' not in client.get(url).get_data(as_text=True)
        data = form_data(client, url, {'nome': 'Nome atualizado', 'cnpj_cpf': '', 'ativo': '1'})
        assert client.post(url, data=data).status_code == 302
        assert db.get_cliente(conn, cid)['cnpj_cpf'] == ''
    finally:
        conn.close()


def test_restauracao_preserva_documento_legado(conn):
    cid = db.insert_cliente(conn, {'nome': 'Cliente arquivo legado'})
    conn.execute('UPDATE clientes SET cnpj_cpf=? WHERE id=?', ('valor antigo', cid))
    conn.commit()
    db.delete_cliente(conn, cid)
    lid = conn.execute("SELECT id FROM lixeira WHERE tipo='cliente' AND ref_id=?", (cid,)).fetchone()[0]
    assert db.restaurar_lixeira(conn, lid) == ('cliente', cid)
    assert db.get_cliente(conn, cid)['cnpj_cpf'] == 'valor antigo'
    db.update_cliente(conn, cid, {'telefone': '11 99999-9999'})
    assert db.get_cliente(conn, cid)['cnpj_cpf'] == 'valor antigo'
