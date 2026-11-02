"""Consulta da lista não depende do conteúdo extenso dos comprovantes."""
import sqlite3
import pytest
import database as db


@pytest.mark.parametrize('json_ids', [None, '', 'quebrado', '[]', '{}', 'null', '12'])
def test_documento_legado_usa_vinculo_principal(json_ids):
    with sqlite3.connect(':memory:') as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE documentos_retirada(movimentacao_id, mov_ids_json)')
        conn.execute('INSERT INTO documentos_retirada VALUES (?,?)', (12, json_ids))
        assert db.movimentos_com_documento(conn, [12, 13]) == {12}


def test_lote_completo_ids_restritos_e_consulta_em_blocos():
    with sqlite3.connect(':memory:') as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE documentos_retirada(movimentacao_id, mov_ids_json)')
        conn.executemany('INSERT INTO documentos_retirada VALUES (?,?)', [
            (1, '[1,2,900]'), (3, '[4]'), (6, '["7",true,8]'), (950, None)])
        assert db.movimentos_com_documento(conn, list(range(1, 1000))) == {1,2,4,8,900,950}
        assert db.movimentos_com_documento(conn, [2]) == {2}
        assert db.movimentos_com_documento(conn, []) == set()


def test_tela_nao_carrega_documentos_inteiros(client, monkeypatch):
    def proibido(*args, **kwargs):
        raise AssertionError('Lista não deve carregar comprovantes completos')
    monkeypatch.setattr(db, 'get_documentos_retirada', proibido)
    assert client.get('/movimentacoes').status_code == 200
