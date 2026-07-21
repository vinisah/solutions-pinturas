"""Testes para registrar_entrada_estoque e registrar_saida_estoque."""
import pytest
import database as db


def _seed_item(conn, produto="Tinta Teste", qtd=10.0, unidade="L"):
    """Helper: insere item de estoque e retorna id."""
    cur = conn.execute(
        "INSERT INTO estoque (produto, categoria, unidade, quantidade, estoque_min, preco_unit, fornecedor, observacoes)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (produto, "Tinta", unidade, qtd, 5.0, 30.0, "Fornecedor X", "")
    )
    conn.commit()
    return cur.lastrowid


class TestRegistrarSaida:
    def test_qty_zero_rejeitada(self, conn):
        item_id = _seed_item(conn)
        ok, msg = db.registrar_saida_estoque(conn, item_id, 0, "Obra", "REF1", "user")
        assert ok is False
        assert "zero" in msg.lower()

    def test_qty_negativa_rejeitada(self, conn):
        item_id = _seed_item(conn)
        ok, msg = db.registrar_saida_estoque(conn, item_id, -3, "Obra", "REF1", "user")
        assert ok is False
        assert "zero" in msg.lower()

    def test_qty_maior_que_disponivel(self, conn):
        item_id = _seed_item(conn, qtd=5.0)
        ok, msg = db.registrar_saida_estoque(conn, item_id, 100, "Obra", "REF1", "user")
        assert ok is False
        assert "insuficiente" in msg.lower()

    def test_item_inexistente(self, conn):
        ok, msg = db.registrar_saida_estoque(conn, 999999, 1, "Obra", "REF1", "user")
        assert ok is False
        assert "encontrado" in msg.lower()

    def test_saida_valida_diminui_estoque(self, conn):
        item_id = _seed_item(conn, qtd=10.0)
        ok, msg = db.registrar_saida_estoque(conn, item_id, 3, "Obra", "REF1", "user")
        assert ok is True
        assert msg == ""
        qtd_final = conn.execute("SELECT quantidade FROM estoque WHERE id=?", (item_id,)).fetchone()[0]
        assert float(qtd_final) == 7.0

    def test_saida_estoque_nao_fica_negativa(self, conn):
        # Duas saídas seguidas: segunda excede o saldo restante → falha e saldo intacto
        item_id = _seed_item(conn, qtd=10.0)
        ok1, _ = db.registrar_saida_estoque(conn, item_id, 8, "Obra", "R1", "user")
        ok2, msg2 = db.registrar_saida_estoque(conn, item_id, 8, "Obra", "R2", "user")
        assert ok1 is True
        assert ok2 is False
        assert "insuficiente" in msg2.lower()
        qtd_final = conn.execute("SELECT quantidade FROM estoque WHERE id=?", (item_id,)).fetchone()[0]
        assert float(qtd_final) == 2.0
        # Saída que falhou não pode ter gerado movimento
        n_movs = conn.execute(
            "SELECT COUNT(*) FROM estoque_movimentos WHERE estoque_id=?", (item_id,)
        ).fetchone()[0]
        assert n_movs == 1

    def test_saida_gera_registro_movimento(self, conn):
        item_id = _seed_item(conn)
        db.registrar_saida_estoque(conn, item_id, 2, "Obra X", "REF99", "joao")
        mov = conn.execute(
            "SELECT * FROM estoque_movimentos WHERE estoque_id=? ORDER BY id DESC LIMIT 1",
            (item_id,)
        ).fetchone()
        assert mov is not None
        assert mov["tipo"]      == "Saída"
        assert float(mov["quantidade"]) == 2.0
        assert mov["origem"]    == "Obra X"
        assert mov["referencia"] == "REF99"
        assert mov["usuario"]   == "joao"


class TestRegistrarEntrada:
    def test_qty_zero_rejeitada(self, conn):
        item_id = _seed_item(conn)
        ok, msg = db.registrar_entrada_estoque(conn, item_id, 0, "Compra", "NF1", "user")
        assert ok is False
        assert "zero" in msg.lower()

    def test_qty_negativa_rejeitada(self, conn):
        item_id = _seed_item(conn)
        ok, msg = db.registrar_entrada_estoque(conn, item_id, -5, "Compra", "NF1", "user")
        assert ok is False

    def test_item_inexistente(self, conn):
        ok, msg = db.registrar_entrada_estoque(conn, 999999, 5, "Compra", "NF1", "user")
        assert ok is False
        assert "encontrado" in msg.lower()

    def test_entrada_valida_aumenta_estoque(self, conn):
        item_id = _seed_item(conn, qtd=10.0)
        ok, _ = db.registrar_entrada_estoque(conn, item_id, 5, "Compra", "NF1", "user")
        assert ok is True
        qtd_final = conn.execute("SELECT quantidade FROM estoque WHERE id=?", (item_id,)).fetchone()[0]
        assert float(qtd_final) == 15.0

    def test_entrada_gera_registro_movimento(self, conn):
        item_id = _seed_item(conn)
        db.registrar_entrada_estoque(conn, item_id, 7, "Compra", "NF42", "maria")
        mov = conn.execute(
            "SELECT * FROM estoque_movimentos WHERE estoque_id=? ORDER BY id DESC LIMIT 1",
            (item_id,)
        ).fetchone()
        assert mov is not None
        assert mov["tipo"]       == "Entrada"
        assert float(mov["quantidade"]) == 7.0
        assert mov["referencia"] == "NF42"
