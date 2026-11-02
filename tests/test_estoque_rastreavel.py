from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import database as db
from exceptions import ValidationError
from services.estoque import ajustar
from tests.forms import form_data, post_form


def item(conn, quantity=10):
    return db.insert_estoque(conn, {'produto': 'Material conferido', 'quantidade': quantity,
                                  'preco_unit': 2.5}, usuario='Maria')


def saldo(conn, id_):
    return db.get_estoque_item(conn, id_)['quantidade']


def test_creation_records_starting_balance_and_actor(conn):
    id_ = item(conn)
    row = db.get_estoque_movimentos_item(conn, id_)[0]
    assert (row['tipo'], row['saldo_anterior'], row['saldo_posterior'], row['usuario']) == ('Saldo inicial', 0, 10, 'Maria')


def test_cadastro_cannot_silently_change_stock(conn):
    id_ = item(conn)
    with pytest.raises(ValidationError, match='alterar o saldo'):
        db.update_estoque(conn, id_, {'produto': 'Mudado', 'quantidade': 20})
    assert saldo(conn, id_) == 10
    assert db.get_estoque_item(conn, id_)['produto'] == 'Material conferido'


def test_metadata_edit_does_not_restore_old_quantity(conn):
    id_ = item(conn)
    db.registrar_saida_estoque(conn, id_, 2, 'Uso', '', 'João')
    db.update_estoque(conn, id_, {'produto': 'Novo nome'}, usuario='Maria')
    assert saldo(conn, id_) == 8
    assert db.get_estoque_movimentos_item(conn, id_)[0]['tipo'] == 'Cadastro'


def test_stale_metadata_form_rejected_after_stock_movement(conn):
    id_ = item(conn)
    version = db.get_estoque_item(conn, id_)['versao']
    db.registrar_entrada_estoque(conn, id_, 1, 'Compra', '', 'João')
    with pytest.raises(ValidationError, match='alterado'):
        db.update_estoque(conn, id_, {'produto': 'Antigo formulário'}, versao=version)
    assert saldo(conn, id_) == 11


def test_adjustment_records_signed_difference_and_reason(conn):
    id_ = item(conn)
    ajustar(conn, id_, '7,5', 'Conferência física', 'Maria', versao=0, chave='ajuste-1')
    row = db.get_estoque_movimentos_item(conn, id_)[0]
    assert (row['tipo'], row['quantidade'], row['saldo_anterior'], row['saldo_posterior']) == ('Ajuste', -2.5, 10, 7.5)
    assert row['referencia'] == 'Conferência física'
    ajustar(conn, id_, '7,5', 'Conferência física', 'Maria', versao=0, chave='ajuste-1')
    assert len(db.get_estoque_movimentos_item(conn, id_)) == 2


@pytest.mark.parametrize('value,reason', [(-1, 'Contagem'), ('nan', 'Contagem'), (3, ''), (3, 'x')])
def test_bad_adjustment_changes_nothing(conn, value, reason):
    id_ = item(conn)
    with pytest.raises(ValidationError):
        ajustar(conn, id_, value, reason, 'Maria', versao=0)
    assert saldo(conn, id_) == 10


def test_replayed_movement_changes_balance_once(conn):
    id_ = item(conn)
    for _ in range(2):
        assert db.registrar_entrada_estoque(conn, id_, 2, 'Compra', 'NF', 'Maria', chave='entrada-1')[0]
    assert saldo(conn, id_) == 12
    assert len(db.get_estoque_movimentos_item(conn, id_)) == 2
    ok, _ = db.registrar_entrada_estoque(conn, id_, 3, 'Compra', 'NF', 'Maria', chave='entrada-1')
    assert not ok and saldo(conn, id_) == 12


def test_creation_replay_does_not_create_second_item(conn):
    first = db.insert_estoque(conn, {'produto': 'Único'}, chave='cadastro-1')
    second = db.insert_estoque(conn, {'produto': 'Único'}, chave='cadastro-1')
    assert first == second


def test_two_concurrent_withdrawals_cannot_oversell(conn):
    id_ = item(conn)
    barrier = Barrier(2)
    def withdraw():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=5)
            return db.registrar_saida_estoque(connection, id_, 7, 'Uso', '', 'Maria')[0]
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(withdraw) for _ in range(2)]
        assert sorted(f.result(timeout=10) for f in futures) == [False, True]
    assert saldo(conn, id_) == 3


def test_two_concurrent_replays_count_once(conn):
    id_ = item(conn)
    barrier = Barrier(2)
    def receive():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=5)
            return db.registrar_entrada_estoque(connection, id_, 1, 'Compra', '', 'Maria', chave='concorrente')[0]
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(receive) for _ in range(2)]
        assert all(f.result(timeout=10) for f in futures)
    assert saldo(conn, id_) == 11


def test_failed_nested_movement_preserves_previous_uncommitted_operation(conn):
    id_ = item(conn)
    assert db.registrar_saida_estoque(conn, id_, 2, 'Uso', '', 'Maria', commit=False)[0]
    assert not db.registrar_saida_estoque(conn, id_, 99, 'Uso', '', 'Maria', commit=False)[0]
    conn.commit()
    assert saldo(conn, id_) == 8


def test_route_requires_operation_token_and_keeps_balance(client, csrf_token):
    conn = db.get_conn(); id_ = item(conn); conn.close()
    response = client.post(f'/estoque/{id_}/entrada', data={'csrf_token': csrf_token, 'quantidade': 2})
    assert response.status_code == 200 and 'Reabra o formulário' in response.get_data(as_text=True)
    conn = db.get_conn()
    assert saldo(conn, id_) == 10
    conn.close()


def test_http_replay_and_wrong_path_token(client):
    conn = db.get_conn(); id_ = item(conn); conn.close()
    url = f'/estoque/{id_}/entrada'
    data = form_data(client, url, {'quantidade': '2', 'origem': 'Compra'})
    assert client.post(url, data=data).status_code == 302
    assert client.post(url, data=data).status_code == 302
    response = client.post(f'/estoque/{id_}/ajuste', data={**data, 'quantidade': '1', 'motivo': 'Contagem', 'versao': '1'})
    assert 'outra operação' in response.get_data(as_text=True)
    conn = db.get_conn(); assert saldo(conn, id_) == 12; conn.close()


def test_only_admin_can_adjust(client_user):
    client, csrf, _ = client_user
    conn = db.get_conn(); id_ = item(conn); conn.close()
    response = client.post(f'/estoque/{id_}/ajuste', data={'csrf_token': csrf, 'quantidade': 1})
    assert response.status_code == 302
    conn = db.get_conn(); assert saldo(conn, id_) == 10; conn.close()


def test_adjustment_form_records_audit(client):
    conn = db.get_conn(); id_ = item(conn); conn.close()
    response = post_form(client, f'/estoque/{id_}/ajuste', data={'quantidade': '9', 'motivo': 'Conferência de hoje'})
    assert response.status_code == 302
    history = client.get(response.headers['Location']).get_data(as_text=True)
    assert 'Conferência de hoje' in history and '10,00 → 9,00' in history
