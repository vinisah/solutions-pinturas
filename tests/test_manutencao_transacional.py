from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import database as db
from exceptions import ValidationError
from services.manutencoes import abrir, concluir


def ferramenta(conn):
    fid = conn.execute("INSERT INTO ferramentas(tipo,numero_tipo,status) VALUES ('Máquina teste',1,'Disponível')").lastrowid
    conn.commit()
    return fid


def test_duas_aberturas_simultaneas_criam_um_servico(conn):
    fid = ferramenta(conn)
    barrier = Barrier(2)
    def enviar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            try:
                abrir(connection, {'ferramenta_id': fid})
                return True
            except ValidationError:
                return False
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: enviar(), range(2))) == [False, True]
    assert conn.execute('SELECT COUNT(*) FROM manutencoes WHERE ferramenta_id=?', (fid,)).fetchone()[0] == 1


def test_abertura_detecta_registro_aberto_mesmo_status_inconsistente(conn):
    fid = ferramenta(conn)
    abrir(conn, {'ferramenta_id': fid})
    conn.execute("UPDATE ferramentas SET status='Disponível' WHERE id=?", (fid,))
    conn.commit()
    with pytest.raises(ValidationError):
        abrir(conn, {'ferramenta_id': fid})


@pytest.mark.parametrize('custo', ['', 'nan', 'inf', '-1', '1.000.000,01', 'abc'])
def test_custo_invalido_preserva_servico_e_ferramenta(conn, custo):
    fid = ferramenta(conn)
    mid = abrir(conn, {'ferramenta_id': fid})
    with pytest.raises(ValidationError):
        concluir(conn, mid, {'descricao': 'Revisão', 'responsavel': 'Oficina', 'custo': custo})
    assert db.get_manutencao(conn, mid)['status'] == 'Em Manutenção'
    assert db.get_ferramenta(conn, fid)['status'] == 'Manutenção'


def test_custo_brasileiro_e_reenvio_preservam_valor_original(conn):
    fid = ferramenta(conn)
    mid = abrir(conn, {'ferramenta_id': fid})
    assert concluir(conn, mid, {'descricao': 'Revisão', 'responsavel': 'Oficina', 'custo': 'R$ 1.234,56'})
    assert concluir(conn, mid, {'descricao': 'Outro', 'responsavel': 'Outra', 'custo': '1'})
    assert db.get_manutencao(conn, mid)['custo'] == 1234.56
    assert db.get_ferramenta(conn, fid)['status'] == 'Disponível'


def test_formulario_preserva_erro_e_conclui_com_custo_brasileiro(client, csrf_token):
    from html.parser import HTMLParser
    from tests.forms import form_data
    connection = db.get_conn()
    fid = ferramenta(connection)
    mid = db.insert_manutencao(connection, {'ferramenta_id': fid})
    connection.close()
    dados = {**form_data(client, f'/manutencoes/{mid}/concluir'), 'csrf_token': csrf_token, 'descricao': 'Troca de rolamento', 'resultado':'Reparada',
             'responsavel': 'Oficina & Filhos', 'custo': 'abc',
             'observacoes': 'Garantia de 90 dias'}
    response = client.post(f'/manutencoes/{mid}/concluir', data=dados)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert 'Troca de rolamento' in page
    assert 'Garantia de 90 dias' in page
    class Inputs(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = {}
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'input':
                self.values[attrs.get('name')] = attrs.get('value')
    fields = Inputs()
    fields.feed(page)
    assert fields.values['responsavel'] == 'Oficina & Filhos'
    assert fields.values['custo'] == 'abc'
    connection = db.get_conn()
    assert db.get_manutencao(connection, mid)['status'] == 'Em Manutenção'
    connection.close()
    dados['custo'] = '1.234,56'
    assert client.post(f'/manutencoes/{mid}/concluir', data=dados).status_code == 302
    connection = db.get_conn()
    assert db.get_manutencao(connection, mid)['custo'] == 1234.56
    assert db.get_ferramenta(connection, fid)['status'] == 'Disponível'
    connection.close()
