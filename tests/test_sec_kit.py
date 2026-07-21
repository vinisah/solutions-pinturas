"""Regressão de segurança — kits/estoque (pentest SEC-02/03/10/11).

Garante que a devolução de kit não pode inflar/roubar estoque nem creditar 2x.
"""
import pytest

import database as db
from exceptions import ValidationError


def _qtd(conn, eid):
    return float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])


def _kit_retirado(conn, estoque_qtd=10, no_kit=4):
    """Cria estoque+kit, retira o kit e devolve (estoque_id, kit_id, retirada_id)."""
    eid = conn.execute(
        "INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor,observacoes)"
        " VALUES (?,?,?,?,?,?,?,?)",
        ("Item Kit", "Cat", "UN", estoque_qtd, 0, 10.0, "F", "")).lastrowid
    kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                       ("K1", "Kit Teste", "Disponível")).lastrowid
    conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                 (kid, "Estoque", eid, "Item Kit", no_kit))
    conn.commit()
    rid, _faltou = db.retirar_kit(conn, kid, None, "Responsavel", "user")
    return eid, kid, rid


class TestSEC02_DevolucaoNaoInflaEstoque:
    def test_qtd_ok_maior_que_saiu_rejeita(self, conn):
        eid, _kid, rid = _kit_retirado(conn)  # saiu 4, estoque agora 6
        antes = _qtd(conn, eid)
        with pytest.raises(ValidationError):
            db.registrar_devolucao_kit(
                conn, rid,
                [{"item_id": eid, "qtd_ok": 999999, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
                "user", aprovado=True)
        assert _qtd(conn, eid) == antes  # estoque NÃO mudou

    def test_soma_maior_que_saiu_rejeita(self, conn):
        eid, _kid, rid = _kit_retirado(conn)
        antes = _qtd(conn, eid)
        with pytest.raises(ValidationError):
            db.registrar_devolucao_kit(
                conn, rid,
                [{"item_id": eid, "qtd_ok": 3, "qtd_faltou": 3, "qtd_quebrou": 0, "qtd_perdeu": 0}],
                "user", aprovado=True)  # 3+3=6 > 4
        assert _qtd(conn, eid) == antes

    def test_devolucao_valida_credita_certo(self, conn):
        eid, _kid, rid = _kit_retirado(conn)  # estoque 6
        db.registrar_devolucao_kit(
            conn, rid,
            [{"item_id": eid, "qtd_ok": 4, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "admin", aprovado=True)
        assert _qtd(conn, eid) == 10.0  # voltou os 4


class TestSEC03_CrossItem:
    def test_item_alheio_ao_kit_rejeita(self, conn):
        eid, _kid, rid = _kit_retirado(conn)
        outro = conn.execute(
            "INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor,observacoes)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("Item Caro Alheio", "Cat", "UN", 1, 0, 999.0, "F", "")).lastrowid
        antes = _qtd(conn, outro)
        with pytest.raises(ValidationError):
            db.registrar_devolucao_kit(
                conn, rid,
                [{"item_id": outro, "qtd_ok": 500, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
                "admin", aprovado=True)
        assert _qtd(conn, outro) == antes  # item alheio intacto


class TestItemDuplicadoNoKit:
    def test_mesmo_item_em_duas_linhas_credita_uma_vez(self, conn):
        # Kit com o MESMO item_id em 2 linhas (5+5). Sai 10; devolve ok=5.
        eid = conn.execute(
            "INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor,observacoes)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("Dup", "C", "UN", 10, 0, 1.0, "F", "")).lastrowid
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KD", "KitDup", "Disponível")).lastrowid
        for _ in range(2):
            conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                         (kid, "Estoque", eid, "Dup", 5))
        conn.commit()
        rid, _faltou = db.retirar_kit(conn, kid, None, "R", "user")
        assert _qtd(conn, eid) == 0.0  # saiu 10
        db.registrar_devolucao_kit(
            conn, rid,
            [{"item_id": eid, "qtd_ok": 5, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0},
             {"item_id": eid, "qtd_ok": 5, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "admin", aprovado=True)
        assert _qtd(conn, eid) == 5.0  # creditou 5 UMA vez, não 10


class TestSEC10_AprovacaoNaoCredita2x:
    def test_aprovar_duas_vezes_credita_uma(self, conn):
        eid, _kid, rid = _kit_retirado(conn)  # estoque 6
        db.registrar_devolucao_kit(
            conn, rid,
            [{"item_id": eid, "qtd_ok": 4, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "user", aprovado=False)
        assert _qtd(conn, eid) == 6.0  # pendente: estoque intacto
        db.aprovar_devolucao_kit(conn, rid, "admin")
        assert _qtd(conn, eid) == 10.0  # creditou 1x
        with pytest.raises(ValidationError):
            db.aprovar_devolucao_kit(conn, rid, "admin")  # 2ª vez rejeita
        assert _qtd(conn, eid) == 10.0  # NÃO creditou de novo
