from tests.forms import post_form
"""Regressão dos achados da revisão xhigh (2026-06-17) — A1..A6, B1..B3.

Cada classe cobre um achado do plano de correção:
  A1 estoque inf/nan na edição direta   A2 devolução não some estoque
  A3 kit item repetido credita total     A4 teto de kits por POST (DoS)
  A5 sessão segue atividade (heartbeat)  A6 qtd atendida 0 não vira NULL
  B1 admin devolvendo retirada pendente  B2 _csv_safe com espaço inicial
  B3 item avulso (id None) na devolução
"""
import datetime
import math

import pytest

import database as db
from exceptions import ValidationError
from helpers import _csv_safe


# ── helpers ─────────────────────────────────────────────────────────
def _ins_estoque(conn, produto, qtd=10):
    return conn.execute(
        "INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor,observacoes)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (produto, "Cat", "UN", qtd, 0, 1.0, "F", "")).lastrowid


def _qtd(conn, eid):
    row = conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()
    return float(row[0]) if row else None


def _kit_simples(conn, eid, no_kit=4, codigo="K1"):
    kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                       (codigo, "Kit Teste", "Disponível")).lastrowid
    conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                 (kid, "Estoque", eid, "Item Kit", no_kit))
    conn.commit()
    return kid


# ── A1: edição direta de estoque rejeita inf/nan e clampa absurdo ────
class TestA1_QuantidadeFinita:
    def test_update_estoque_rejeita_inf_nan(self, conn):
        eid = _ins_estoque(conn, "EstInf")
        with pytest.raises(ValidationError):
            db.update_estoque(conn, eid, {
                "produto": "EstInf", "categoria": "C", "unidade": "UN",
                "quantidade": "1e999", "estoque_min": "nan", "preco_unit": "-5",
                "fornecedor": "F", "observacoes": "",
            })
        row = conn.execute("SELECT quantidade, estoque_min, preco_unit FROM estoque WHERE id=?",
                           (eid,)).fetchone()
        assert math.isfinite(float(row[0])) and 0 <= float(row[0]) <= 1_000_000
        assert math.isfinite(float(row[1]))
        assert float(row[2]) >= 0  # preço com piso 0

    def test_insert_estoque_rejeita_excesso_sem_inventar_saldo(self, conn):
        with pytest.raises(ValidationError):
            db.insert_estoque(conn, {
                "produto": "EstBig", "categoria": "C", "unidade": "UN",
                "quantidade": "9e12", "estoque_min": "0", "preco_unit": "1",
                "fornecedor": "F", "observacoes": "",
            })
        assert conn.execute("SELECT id FROM estoque WHERE produto='EstBig'").fetchone() is None


# ── A2: reposição que falha bloqueia (item excluído do estoque) ──────
class TestA2_ReposicaoFalhaBloqueia:
    def test_item_excluido_bloqueia_devolucao(self, conn):
        eid = _ins_estoque(conn, "EstDel", qtd=10)
        kid = _kit_simples(conn, eid, no_kit=4)
        rid, _ = db.retirar_kit(conn, kid, None, "Resp", "user")  # saiu 4, status Em Campo
        conn.execute("DELETE FROM estoque WHERE id=?", (eid,))    # item some do estoque
        conn.commit()
        with pytest.raises(ValidationError):
            db.registrar_devolucao_kit(
                conn, rid,
                [{"item_id": eid, "qtd_ok": 4, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
                "admin", aprovado=True)
        # rollback reverteu o status — NÃO virou Devolvido
        assert db.get_kit_retirada(conn, rid)["status"] == "Em Campo"


# ── A3: kit com item repetido devolve o TOTAL ────────────────────────
class TestA3_ItemRepetido:
    def test_agrupa_itens_por_id_soma(self, conn):
        itens = [{"item_id": 5, "item_nome": "X", "quantidade": 5, "tipo": "Estoque"},
                 {"item_id": 5, "item_nome": "X", "quantidade": 5, "tipo": "Estoque"},
                 {"item_id": None, "item_nome": "Avulso", "quantidade": 2, "tipo": "Avulso"}]
        ag = db._agrupa_itens_por_id(itens)
        estoque = [i for i in ag if i["item_id"] == 5]
        avulsos = [i for i in ag if i["item_id"] is None]
        assert len(estoque) == 1 and estoque[0]["quantidade"] == 10.0  # somou 5+5
        assert len(avulsos) == 1  # avulso fica separado

    def _setup_dup(self):
        conn = db.get_conn()
        eid = _ins_estoque(conn, "DupTela", qtd=10)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KDT", "KitDup", "Disponível")).lastrowid
        for _ in range(2):
            conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                         (kid, "Estoque", eid, "DupTela", 5))
        conn.commit()
        rid, _ = db.retirar_kit(conn, kid, None, "R", "user")  # saiu 10 → estoque 0
        conn.close()
        return eid, rid

    def test_tela_devolucao_um_campo_com_total(self, client):
        eid, rid = self._setup_dup()
        html = client.get(f"/kits/devolver/{rid}").get_data(as_text=True)
        assert html.count(f'name="ok_{eid}"') == 1     # antes: 2 inputs de mesmo nome
        assert 'value="10,00"' in html                  # default = total (5+5), não 5

    def test_devolver_total_credita_total(self, client, csrf_token):
        eid, rid = self._setup_dup()
        r = client.post(f"/kits/devolver/{rid}", data={"csrf_token": csrf_token, f"ok_{eid}": "10"})
        assert r.status_code == 302
        conn = db.get_conn()
        q = _qtd(conn, eid)
        conn.close()
        assert q == 10.0  # voltou os 10, não 5


# ── A4: teto no nº de kits por POST ──────────────────────────────────
class TestA4_TetoKits:
    def test_mais_de_50_kits_bloqueia(self, client, csrf_token):
        conn = db.get_conn()
        before = conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0]
        conn.close()
        r = post_form(client, "/kits/retirar", data={
            "csrf_token": csrf_token, "responsavel_id": "1",
            "kit_ids": [str(i) for i in range(1, 61)],  # 60 > 50
        })
        assert r.status_code == 200
        conn = db.get_conn()
        after = conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0]
        conn.close()
        assert after == before  # nada foi retirado


# ── A5: request normal renova last_seen (sem depender do ping JS) ────
class TestA5_SessaoSegueAtividade:
    def test_request_renova_last_seen_evita_cleanup(self, client):
        with client.session_transaction() as sess:
            token = sess.get("session_token")
        assert token
        old = (datetime.datetime.now() - datetime.timedelta(hours=9)).isoformat(timespec="seconds")
        conn = db.get_conn()
        conn.execute("UPDATE user_sessions SET last_seen=? WHERE session_token=?", (old, token))
        conn.commit()
        conn.close()
        # request autenticado normal (NÃO /api/ping) deve atualizar last_seen
        assert client.get("/setup").status_code == 200
        conn = db.get_conn()
        db.cleanup_stale_sessions(conn, minutes=8 * 60)
        row = db.get_session_by_token(conn, token)
        conn.close()
        assert row is not None  # request renovou → sessão preservada


# ── A6: quantidade atendida 0 grava 0, não NULL ──────────────────────
class TestA6_QtdAtendidaZero:
    def test_qtd_zero_grava_zero(self, conn):
        pid = db.criar_pedido(conn, "Solic", None, "", "",
                              [{"nome": "Item A", "quantidade": 5, "unidade": "UN", "tipo": "outro"}],
                              "tester")
        item_id = conn.execute("SELECT id FROM pedido_itens WHERE pedido_id=?", (pid,)).fetchone()[0]
        db.confirmar_itens_pedido(conn, pid, [
            {"item_id": item_id, "status_item": "Parcial",
             "quantidade_atendida": 0.0, "motivo_falta": "nada entregue"}
        ])
        qa = conn.execute("SELECT quantidade_atendida FROM pedido_itens WHERE id=?",
                          (item_id,)).fetchone()[0]
        assert qa is not None       # NÃO virou NULL
        assert float(qa) == 0.0     # zero real preservado


# ── B1: admin devolvendo retirada já pendente → info, sem finalizar ──
class TestB1_DevolverPendente:
    def test_admin_devolver_pendente_redireciona_sem_erro(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, "EstPend", qtd=10)
        kid = _kit_simples(conn, eid, no_kit=4, codigo="KP")
        rid, _ = db.retirar_kit(conn, kid, None, "R", "user")
        # user comum devolve → status 'Aguardando Aprovação'
        db.registrar_devolucao_kit(
            conn, rid,
            [{"item_id": eid, "qtd_ok": 0, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "comum", aprovado=False)
        conn.close()
        # admin abre /kits/devolver direto (URL velha) — deve ir p/ aprovação, sem ValidationError
        r = client.post(f"/kits/devolver/{rid}", data={"csrf_token": csrf_token},
                        follow_redirects=True)
        assert r.status_code == 200
        assert "aguarda aprovação".encode("utf-8") in r.data
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM kit_retiradas WHERE id=?", (rid,)).fetchone()[0]
        conn.close()
        assert st == "Aguardando Aprovação"  # não finalizou


# ── B2: _csv_safe neutraliza fórmula após espaço inicial ─────────────
class TestB2_CsvSafeEspaco:
    def test_formula_apos_espaco_neutralizada(self):
        assert _csv_safe(" =SUM(A1)").startswith("'")
        assert _csv_safe("  @cmd").startswith("'")
        assert _csv_safe(" -cmd+x").startswith("'")  # '-' mas não é número

    def test_numero_com_espaco_preservado(self):
        assert _csv_safe(" 150") == " 150"          # não-fórmula → intacto
        assert _csv_safe(" -150.00") == " -150.00"  # negativo legítimo → intacto

    def test_comportamento_basico_mantido(self):
        assert _csv_safe("=x").startswith("'")
        assert _csv_safe("-150.00") == "-150.00"
        assert _csv_safe("Tinta") == "Tinta"


# ── B3: item avulso (id None) não quebra e tem perda registrada ──────
class TestB3_AvulsoNone:
    def test_avulso_devolve_sem_crash_e_registra_perda(self, conn):
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KA", "KitAvulso", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Avulso", None, "Luva", 2))
        conn.commit()
        rid, _ = db.retirar_kit(conn, kid, None, "R", "user")
        status = db.registrar_devolucao_kit(
            conn, rid,
            [{"item_id": None, "item_nome": "Luva",
              "qtd_ok": 1, "qtd_faltou": 1, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "admin", aprovado=True)
        assert status == "Devolvido"
        itens = db.get_kit_retirada(conn, rid).get("devolucao") or []
        assert any(i.get("item_id") is None and float(i.get("qtd_faltou") or 0) == 1 for i in itens)

    def test_item_estoque_alheio_ainda_rejeitado_com_avulso(self, conn):
        # Garante que o ramo None não afrouxa a checagem cross-item p/ itens de estoque.
        eid = _ins_estoque(conn, "EstReal", qtd=10)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KM", "KitMisto", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Avulso", None, "Pincel", 1))
        conn.commit()
        rid, _ = db.retirar_kit(conn, kid, None, "R", "user")
        alheio = _ins_estoque(conn, "Alheio", qtd=1)
        with pytest.raises(ValidationError):
            db.registrar_devolucao_kit(
                conn, rid,
                [{"item_id": alheio, "qtd_ok": 99, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
                "admin", aprovado=True)
