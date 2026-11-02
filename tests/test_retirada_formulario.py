from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import database as db
from services.movimentacoes import retirar_lote
from tests.forms import form_data
from tests.test_retirada_comprovante_atomico import ferramentas, dados


def test_reenvio_simultaneo_usa_o_mesmo_comprovante(conn):
    ids = ferramentas(conn)
    payload = dados(conn)
    barrier = Barrier(2)
    def enviar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return retirar_lote(connection, ids, payload, 'Conferente', chave='retirada-concorrente')
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: enviar(), range(2)))
    assert resultados[0] == resultados[1]
    assert len(resultados[0][0]) == 2
    assert conn.execute('SELECT COUNT(*) FROM movimentacoes WHERE ferramenta_id IN (?,?)', ids).fetchone()[0] == 2


def test_reenvio_antigo_nao_recria_retirada_apos_devolucao(conn):
    ids = ferramentas(conn, 1)
    payload = dados(conn)
    resultado = retirar_lote(conn, ids, payload, 'Conferente', chave='retirada-antiga')
    db.concluir_movimentacao(conn, resultado[0][0])
    assert retirar_lote(conn, ids, payload, 'Conferente', chave='retirada-antiga') == resultado
    assert db.get_ferramenta(conn, ids[0])['status'] == 'Disponível'
    with pytest.raises(db.ValidationError, match='outros dados'):
        retirar_lote(conn, ids, {**payload, 'destino': 'Outra obra'}, 'Conferente', chave='retirada-antiga')


@pytest.mark.parametrize('status', ['Inativo', 'Férias'])
def test_responsavel_nao_ativo_impede_retirada(conn, status):
    ids = ferramentas(conn, 1)
    payload = dados(conn)
    conn.execute('UPDATE funcionarios SET status=? WHERE id=?', (status, payload['responsavel_id']))
    conn.commit()
    with pytest.raises(db.ValidationError, match='ativo'):
        retirar_lote(conn, ids, payload, 'Conferente')
    assert db.get_ferramenta(conn, ids[0])['status'] == 'Disponível'


def test_erro_preserva_ferramentas_datas_e_anotacoes(client):
    conn = db.get_conn()
    ids = ferramentas(conn)
    payload = dados(conn)
    conn.close()
    url = '/movimentacoes/nova'
    payload.update({'ferramenta_ids': [str(i) for i in ids], 'data_retorno': '2026-09-17', 'motivo': 'Anotação para conferir'})
    formulario = form_data(client, url, payload)
    response = client.post(url, data=formulario)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'não pode ser anterior' in html
    assert 'value="2026-09-17"' in html
    assert 'value="Anotação para conferir"' in html
    for fid in ids:
        assert f'value="{fid}" selected' in html
    formulario['data_retorno'] = '2026-09-20'
    assert client.post(url, data=formulario).status_code == 302


def test_sem_identificacao_assinada_nao_registra(client, csrf_token):
    conn = db.get_conn()
    ids = ferramentas(conn, 1)
    payload = dados(conn)
    conn.close()
    response = client.post('/movimentacoes/nova', data={**payload,
        'ferramenta_ids': [str(ids[0])], 'csrf_token': csrf_token, 'form_token': 'token-antigo'})
    assert response.status_code == 200
    assert 'Reabra o formulário' in response.get_data(as_text=True)
    conn = db.get_conn()
    assert db.get_ferramenta(conn, ids[0])['status'] == 'Disponível'
    conn.close()


def test_responsavel_inativado_com_formulario_aberto_preserva_selecao(client):
    conn = db.get_conn()
    ids = ferramentas(conn, 1)
    payload = dados(conn)
    payload['ferramenta_ids'] = [str(ids[0])]
    formulario = form_data(client, '/movimentacoes/nova', payload)
    conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (payload['responsavel_id'],))
    conn.commit()
    try:
        response = client.post('/movimentacoes/nova', data=formulario)
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert 'Responsável indisponível' in html
        assert f'value="{payload["responsavel_id"]}" selected' in html
        assert db.get_ferramenta(conn, ids[0])['status'] == 'Disponível'
        assert conn.execute('SELECT COUNT(*) FROM movimentacoes WHERE ferramenta_id=?', (ids[0],)).fetchone()[0] == 0
    finally:
        conn.close()
