"""Testes para criar_pedido e confirmar_itens_pedido."""
import pytest
import database as db
from exceptions import ValidationError, CampoObrigatorioError, StatusInvalidoError


def _itens_validos(n=1):
    return [{"nome": f"Item {i}", "quantidade": 1, "unidade": "UN", "tipo": "outro"}
            for i in range(n)]


class TestCriarPedido:
    def test_solicitante_vazio_levanta(self, conn):
        with pytest.raises(CampoObrigatorioError) as exc:
            db.criar_pedido(conn, "", None, "", "", _itens_validos(), "user")
        assert exc.value.campo == "solicitante"

    def test_solicitante_so_espacos_levanta(self, conn):
        with pytest.raises(CampoObrigatorioError):
            db.criar_pedido(conn, "   ", None, "", "", _itens_validos(), "user")

    def test_itens_vazio_levanta(self, conn):
        with pytest.raises(ValidationError):
            db.criar_pedido(conn, "Pedro", None, "", "", [], "user")

    def test_item_sem_nome_levanta(self, conn):
        itens = [{"nome": "Bom", "quantidade": 1, "unidade": "UN"},
                 {"nome": "",    "quantidade": 1, "unidade": "UN"}]
        with pytest.raises(CampoObrigatorioError) as exc:
            db.criar_pedido(conn, "Pedro", None, "", "", itens, "user")
        assert "itens[1].nome" in exc.value.campo

    def test_pedido_valido_persiste(self, conn):
        pid = db.criar_pedido(conn, "Pedro Teste", None, "Obra A", "obs", _itens_validos(2), "user")
        assert pid is not None
        # Confere persistência
        row = conn.execute("SELECT * FROM pedidos WHERE id=?", (pid,)).fetchone()
        assert row["solicitante"] == "Pedro Teste"
        # 2 itens devem existir
        cnt = conn.execute("SELECT COUNT(*) FROM pedido_itens WHERE pedido_id=?", (pid,)).fetchone()[0]
        assert cnt == 2

    @pytest.mark.parametrize("quantidade", [-1, 0, "nan", "inf", "abc", 1_000_001])
    def test_quantidade_invalida_levanta(self, conn, quantidade):
        itens = [{"nome": "Item inválido", "quantidade": quantidade, "unidade": "UN"}]
        with pytest.raises(ValidationError, match="Quantidade"):
            db.criar_pedido(conn, "Pedro", None, "", "", itens, "user")


class TestConfirmarItensPedido:
    def _criar_pedido_com_itens(self, conn, n_itens=2):
        pid = db.criar_pedido(conn, "Test", None, "", "", _itens_validos(n_itens), "user")
        item_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM pedido_itens WHERE pedido_id=? ORDER BY id", (pid,)
        ).fetchall()]
        return pid, item_ids

    def test_status_invalido_levanta(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        with pytest.raises(StatusInvalidoError):
            db.confirmar_itens_pedido(conn, pid, [
                {"item_id": item_ids[0], "status_item": "STATUS_INVALIDO"}
            ])

    def test_todos_atendidos_resulta_concluido(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 2)
        db.confirmar_itens_pedido(conn, pid, [
            {"item_id": item_ids[0], "status_item": "Atendido", "motivo_sem_estoque": "Compra direta NF teste"},
            {"item_id": item_ids[1], "status_item": "Atendido", "motivo_sem_estoque": "Compra direta NF teste"},
        ])
        status = conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()[0]
        assert status == "Concluído"

    def test_todos_falta_resulta_nao_atendido(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 2)
        db.confirmar_itens_pedido(conn, pid, [
            {"item_id": item_ids[0], "status_item": "Falta", "motivo_falta": "Sem saldo"},
            {"item_id": item_ids[1], "status_item": "Falta", "motivo_falta": "Sem saldo"},
        ])
        status = conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()[0]
        assert status == "Não Atendido"

    def test_misto_resulta_concluido_c_faltas(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 2)
        db.confirmar_itens_pedido(conn, pid, [
            {"item_id": item_ids[0], "status_item": "Atendido", "motivo_sem_estoque": "Compra direta NF teste"},
            {"item_id": item_ids[1], "status_item": "Falta", "motivo_falta": "Sem saldo"},
        ])
        status = conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()[0]
        assert status == "Concluído c/ Faltas"

    def test_motivo_falta_persiste(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        db.confirmar_itens_pedido(conn, pid, [
            {"item_id": item_ids[0], "status_item": "Falta", "motivo_falta": "Sem fornecedor"},
        ])
        row = conn.execute(
            "SELECT motivo_falta FROM pedido_itens WHERE id=?", (item_ids[0],)
        ).fetchone()
        assert row["motivo_falta"] == "Sem fornecedor"

    def test_nao_aceita_entrega_acima_da_solicitada(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        with pytest.raises(ValidationError, match="entre 0 e 1"):
            db.confirmar_itens_pedido(conn, pid, [{
                "item_id": item_ids[0], "status_item": "Atendido", "motivo_sem_estoque": "Compra direta NF teste",
                "quantidade_atendida": 2,
            }])

    def test_nao_aceita_parcial_com_quantidade_total(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        with pytest.raises(ValidationError, match="Item parcial"):
            db.confirmar_itens_pedido(conn, pid, [{
                "item_id": item_ids[0], "status_item": "Parcial",
                "quantidade_atendida": 1,
            }])

    def test_nao_aceita_falta_com_quantidade_entregue(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        with pytest.raises(ValidationError, match="marcado como falta"):
            db.confirmar_itens_pedido(conn, pid, [{
                "item_id": item_ids[0], "status_item": "Falta",
                "quantidade_atendida": 0.5,
            }])

    def test_atendido_sem_quantidade_assume_total_solicitado(self, conn):
        pid, item_ids = self._criar_pedido_com_itens(conn, 1)
        db.confirmar_itens_pedido(conn, pid, [{
            "item_id": item_ids[0], "status_item": "Atendido", "motivo_sem_estoque": "Compra direta NF teste",
        }])
        qtd = conn.execute(
            "SELECT quantidade_atendida FROM pedido_itens WHERE id=?", (item_ids[0],)
        ).fetchone()[0]
        assert qtd == 1
