import pytest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import database as db
from exceptions import ValidationError
from tests.forms import form_data


def preparar(conn, saldos=(10, 10)):
    obra = conn.execute("INSERT INTO obras(nome,status) VALUES ('Destino teste','Em Andamento')").lastrowid
    conn.commit()
    ids = [db.insert_estoque(conn, {'produto': f'Material {i}', 'quantidade': qtd,
                                  'preco_unit': 2.5}) for i, qtd in enumerate(saldos)]
    pedido = db.criar_pedido(conn, 'Responsável', None, 'Destino teste', '',
                            [{'nome': 'Material', 'item_id': i, 'quantidade': 3} for i in ids],
                            'Maria', obra_id=obra)
    confirmacoes = [{'item_id': i['id'], 'status_item': 'Atendido'}
                    for i in db.get_pedido(conn, pedido)['itens']]
    return pedido, ids, confirmacoes


def test_entrega_baixa_estoque_e_custo_uma_vez(conn):
    pedido, ids, confirmacoes = preparar(conn)
    for _ in range(2):
        assert db.confirmar_itens_pedido(conn, pedido, confirmacoes, usuario='Maria', chave='entrega') == 'Concluído'
    assert [db.get_estoque_item(conn, i)['quantidade'] for i in ids] == [7, 7]
    moves = db.get_pedido(conn, pedido)['movimentos']
    assert len(moves) == 2
    assert sum(m['valor_total'] for m in moves) == 15
    assert all(m['usuario'] == 'Maria' and m['pedido_item_id'] for m in moves)
    with pytest.raises(ValidationError, match='histórico'):
        db.delete_pedido(conn, pedido)
    assert db.get_pedido(conn, pedido)


def test_falha_no_ultimo_item_desfaz_entrega_inteira(conn):
    pedido, ids, confirmacoes = preparar(conn, (10, 1))
    with pytest.raises(ValidationError):
        db.confirmar_itens_pedido(conn, pedido, confirmacoes, chave='falha')
    assert [db.get_estoque_item(conn, i)['quantidade'] for i in ids] == [10, 1]
    current = db.get_pedido(conn, pedido)
    assert current['status'] == 'Pendente' and current['movimentos'] == []
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='falha'").fetchone()
    assert all(i['quantidade_atendida'] is None for i in current['itens'])


def test_cancelamento_impede_baixa(conn):
    pedido, ids, confirmacoes = preparar(conn)
    assert db.cancelar_pedido(conn, pedido)
    assert not db.cancelar_pedido(conn, pedido)
    with pytest.raises(ValidationError):
        db.confirmar_itens_pedido(conn, pedido, confirmacoes)
    assert db.get_estoque_item(conn, ids[0])['quantidade'] == 10


def test_avulso_exige_comprovante(conn):
    pedido = db.criar_pedido(conn, 'Maria', None, '', '', [{'nome': 'Avulso', 'quantidade': 1}], 'Maria')
    item = db.get_pedido(conn, pedido)['itens'][0]
    confirmation = {'item_id': item['id'], 'status_item': 'Atendido'}
    with pytest.raises(ValidationError, match='origem'):
        db.confirmar_itens_pedido(conn, pedido, [confirmation])
    confirmation['motivo_sem_estoque'] = 'Compra direta NF 123'
    db.confirmar_itens_pedido(conn, pedido, [confirmation])
    result = db.get_pedido(conn, pedido)
    assert result['itens'][0]['motivo_sem_estoque'] == 'Compra direta NF 123'
    assert not result['movimentos']


def test_duas_confirmacoes_simultaneas_so_entregam_uma_vez(conn):
    pedido, ids, confirmacoes = preparar(conn, (10,))
    barrier = Barrier(2)
    def entregar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            try:
                db.confirmar_itens_pedido(connection, pedido, confirmacoes)
                return True
            except ValidationError:
                return False
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: entregar(), range(2)))
    assert sorted(results) == [False, True]
    assert db.get_estoque_item(conn, ids[0])['quantidade'] == 7
    assert len(db.get_pedido(conn, pedido)['movimentos']) == 1


def test_epi_exige_recebedor_e_registra_ca(conn):
    pedido, ids, confirmacoes = preparar(conn, (10,))
    db.update_estoque(conn, ids[0], {'tipo_item': 'EPI', 'epi': 1, 'ca': '12345'})
    with pytest.raises(ValidationError, match='funcionário'):
        db.confirmar_itens_pedido(conn, pedido, confirmacoes)
    fid = conn.execute("INSERT INTO funcionarios(nome,funcao,status) VALUES ('Recebedor','Pintor','Ativo')").lastrowid
    conn.commit()
    db.confirmar_itens_pedido(conn, pedido, confirmacoes, funcionario_id=fid)
    movement = db.get_pedido(conn, pedido)['movimentos'][0]
    assert (movement['funcionario_id'], movement['ca']) == (fid, '12345')
    assert movement['funcionario_nome'] == 'Recebedor'


def test_http_sem_identificacao_nao_entrega(client):
    conn = db.get_conn()
    pedido, ids, confirmacoes = preparar(conn, (10,))
    url = f'/pedidos/{pedido}/concluir'
    values = form_data(client, url, {f"status_{confirmacoes[0]['item_id']}": 'Atendido'})
    values.pop('operacao_token')
    response = client.post(url, data=values)
    assert response.status_code == 200
    assert 'Reabra o formulário' in response.get_data(as_text=True)
    assert db.get_estoque_item(conn, ids[0])['quantidade'] == 10
    conn.close()


def test_criacao_reenviada_cria_um_pedido(client):
    conn = db.get_conn()
    obra = conn.execute("INSERT INTO obras(nome,status) VALUES ('Obra criação','Em Andamento')").lastrowid
    conn.commit()
    values = form_data(client, '/pedidos/novo', {
        'solicitante': 'Criação repetida', 'obra_id': str(obra),
        'item_nome[]': ['Produto avulso'], 'item_qtd[]': ['1,5'],
        'item_unidade[]': ['UN'], 'item_tipo[]': ['outro'], 'item_id[]': ['']})
    locations = [client.post('/pedidos/novo', data=values).headers['Location'] for _ in range(2)]
    assert locations[0] == locations[1]
    assert conn.execute("SELECT COUNT(*) FROM pedidos WHERE solicitante='Criação repetida'").fetchone()[0] == 1
    conn.close()


def test_leitor_nao_ve_controles_de_mutacao(client_viewer):
    client, _ = client_viewer
    conn = db.get_conn()
    pedido, _, _ = preparar(conn, (10,))
    listing = client.get('/pedidos').get_data(as_text=True)
    details = client.get(f'/pedidos/{pedido}').get_data(as_text=True)
    assert 'href="/pedidos/novo"' not in listing
    assert f'action="/pedidos/{pedido}/iniciar"' not in listing + details
    assert f'action="/pedidos/{pedido}/cancelar"' not in listing + details
    conn.close()


def test_formulario_erro_preserva_dados_e_reenvio_nao_duplica(client):
    conn = db.get_conn()
    pedido, ids, confirmacoes = preparar(conn, (10,))
    item = confirmacoes[0]['item_id']
    url = f'/pedidos/{pedido}/concluir'
    values = form_data(client, url, {f'status_{item}': 'Parcial',
                                     f'qtd_atendida_{item}': '2,5'})
    response = client.post(url, data=values)
    assert response.status_code == 200
    assert 'value="2,5"' in response.get_data(as_text=True)
    assert db.get_estoque_item(conn, ids[0])['quantidade'] == 10
    values[f'motivo_{item}'] = 'Entrega restante pendente'
    for _ in range(2):
        assert client.post(url, data=values).status_code == 302
    assert db.get_estoque_item(conn, ids[0])['quantidade'] == 7.5
    page = client.get(f'/pedidos/{pedido}').get_data(as_text=True)
    assert 'Baixas de estoque desta entrega' in page
    conn.close()
