from tests.forms import post_form
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import database as db
from exceptions import ValidationError


def test_numeracao_concorrente_nao_repete(conn):
    tipo = 'Numeração simultânea'
    db.insert_categoria_ferramenta(conn, tipo)
    barrier = Barrier(2)
    def cadastrar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.insert_ferramenta(connection, {'tipo': tipo})
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: cadastrar(), range(2)))
    assert len(set(ids)) == 2
    numeros = [r[0] for r in conn.execute('SELECT numero_tipo FROM ferramentas WHERE tipo=?', (tipo,))]
    assert sorted(numeros) == [1, 2]


@pytest.mark.parametrize('status', ['Em Uso', 'Manutenção', 'Inválido'])
def test_cadastro_nao_cria_estado_sem_registro(conn, status):
    tipo = 'Estado de cadastro'
    db.insert_categoria_ferramenta(conn, tipo)
    with pytest.raises(ValidationError):
        db.insert_ferramenta(conn, {'tipo': tipo, 'status': status})
    assert not conn.execute('SELECT 1 FROM ferramentas WHERE tipo=?', (tipo,)).fetchone()


def test_edicao_nao_libera_manutencao(conn):
    tipo = 'Proteção manutenção'
    db.insert_categoria_ferramenta(conn, tipo)
    fid = db.insert_ferramenta(conn, {'tipo': tipo})
    mid = db.insert_manutencao(conn, {'ferramenta_id': fid})
    with pytest.raises(ValidationError):
        db.update_ferramenta(conn, fid, {'status': 'Disponível'})
    with pytest.raises(ValidationError):
        db.update_ferramenta(conn, fid, {'local': 'Obra distante'})
    assert db.get_manutencao(conn, mid)['status'] == 'Em Manutenção'
    assert db.get_ferramenta(conn, fid)['status'] == 'Manutenção'


def test_formulario_preserva_observacao_apos_erro(client, csrf_token):
    conn = db.get_conn()
    tipo = 'Formulário ferramenta'
    db.insert_categoria_ferramenta(conn, tipo)
    fid = db.insert_ferramenta(conn, {'tipo': tipo})
    conn.close()

    response = post_form(client, f'/ferramentas/editar/{fid}', data={
        'csrf_token': csrf_token, 'status': 'Em Uso', 'observacoes': 'Conferência preservada'})
    assert response.status_code == 200
    assert 'Conferência preservada' in response.get_data(as_text=True)
    assert post_form(client, f'/ferramentas/editar/{fid}', data={
        'csrf_token': csrf_token, 'observacoes': 'Conferência preservada'}).status_code == 302
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['observacoes'] == 'Conferência preservada'
    conn.close()


def test_leitor_nao_recebe_acoes_de_escrita(client_user):
    client, _, _ = client_user
    html = client.get('/ferramentas').get_data(as_text=True)
    assert '/ferramentas/nova' not in html
    assert '/ferramentas/editar/' not in html
    assert '/manutencao/nova' not in html
    assert '/ferramentas/categorias' not in html
    assert '/ferramentas/marcas' not in html


def test_envio_manutencao_usa_tela_de_confirmacao(client):
    conn = db.get_conn()
    tipo = 'Tela de confirmação'
    db.insert_categoria_ferramenta(conn, tipo)
    fid = db.insert_ferramenta(conn, {'tipo': tipo})
    conn.close()
    html = client.get('/ferramentas').get_data(as_text=True)
    assert f'href="/ferramentas/{fid}/manutencao/nova"' in html
    assert "return confirm('Enviar esta ferramenta" not in html
    tela = client.get(f'/ferramentas/{fid}/manutencao/nova').get_data(as_text=True)
    assert 'Confirmar envio' in tela
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['status'] == 'Disponível'
    conn.close()
