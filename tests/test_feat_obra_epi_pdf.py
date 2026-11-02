"""Feature 2026-06-24 — Centro de custo (obra obrigatória) + EPI/CA + PDFs nota fiscal."""
from tests.forms import post_form, form_data
import pytest

import database as db
from exceptions import ValidationError
from pdf_nf import build_nf_pdf


# ── helpers ─────────────────────────────────────────────────────────
def _ins_estoque(conn, produto="Tinta", qtd=20, preco=10.0, epi=0, ca=""):
    return conn.execute(
        "INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,"
        "fornecedor,observacoes,epi,ca) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (produto, "Cat", "UN", qtd, 0, preco, "F", "", epi, ca)).lastrowid


def _ins_obra(conn, nome="Obra X"):
    return conn.execute("INSERT INTO obras (nome,status) VALUES (?,?)",
                        (nome, "Em Andamento")).lastrowid


def _ins_func(conn, nome="Fulano"):
    return conn.execute(
        "INSERT INTO funcionarios (nome,funcao,status,data_admissao) VALUES (?,?,?,?)",
        (nome, "Pintor", "Ativo", "2024-01-01")).lastrowid


def _qtd(conn, eid):
    return float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])


# ── migração ────────────────────────────────────────────────────────
class TestMigracao:
    def test_colunas_novas(self, conn):
        e = {r["name"] for r in conn.execute("PRAGMA table_info(estoque)").fetchall()}
        assert {"epi", "ca"} <= e
        m = {r["name"] for r in conn.execute("PRAGMA table_info(estoque_movimentos)").fetchall()}
        assert {"obra_id", "funcionario_id", "valor_unit", "valor_total", "ca"} <= m
        p = {r["name"] for r in conn.execute("PRAGMA table_info(pedidos)").fetchall()}
        assert "obra_id" in p


# ── camada db: custo + EPI ──────────────────────────────────────────
class TestCustoEpiDB:
    def test_saida_grava_obra_e_custo(self, conn):
        eid = _ins_estoque(conn, preco=10.0, qtd=20)
        oid = _ins_obra(conn)
        conn.commit()
        ok, _ = db.registrar_saida_estoque(conn, eid, 3, "Obra: X", "", "user", obra_id=oid)
        assert ok
        m = conn.execute("SELECT obra_id,valor_unit,valor_total FROM estoque_movimentos "
                         "WHERE estoque_id=? ORDER BY id DESC", (eid,)).fetchone()
        assert m["obra_id"] == oid
        assert float(m["valor_total"]) == 30.0
        assert float(m["valor_unit"]) == 10.0

    def test_get_custo_por_obra_soma(self, conn):
        eid = _ins_estoque(conn, preco=5.0, qtd=100)
        oid = _ins_obra(conn, "ObraC")
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 4, "Obra", "", "u", obra_id=oid)
        db.registrar_saida_estoque(conn, eid, 6, "Obra", "", "u", obra_id=oid)
        custo = [o for o in db.get_custo_por_obra(conn) if o["obra_id"] == oid][0]
        assert float(custo["total"]) == 50.0  # (4+6) × 5
        assert custo["n_movimentos"] == 2

    def test_saida_epi_grava_func_e_ca(self, conn):
        eid = _ins_estoque(conn, produto="Luva", epi=1, ca="CA-12345", qtd=10)
        fid = _ins_func(conn)
        conn.commit()
        ok, _ = db.registrar_saida_estoque(conn, eid, 2, "EPI", "", "u", funcionario_id=fid)
        assert ok
        m = conn.execute("SELECT funcionario_id,ca FROM estoque_movimentos "
                         "WHERE estoque_id=? ORDER BY id DESC", (eid,)).fetchone()
        assert m["funcionario_id"] == fid and m["ca"] == "CA-12345"
        entregas = db.get_epi_entregas(conn, fid)
        assert len(entregas) == 1 and entregas[0]["produto"] == "Luva"


# ── rota: saída avulsa de material exige obra ───────────────────────
class TestSaidaAvulsaObra:
    def test_recusa_sem_obra(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn)
        conn.commit()
        antes = _qtd(conn, eid)
        conn.close()
        r = post_form(client, f"/estoque/{eid}/saida", data={"csrf_token": csrf_token, "quantidade": "2"})
        assert r.status_code == 200  # re-render com erro (não redireciona)
        conn = db.get_conn()
        assert _qtd(conn, eid) == antes  # nada saiu
        conn.close()

    def test_aceita_com_obra(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, qtd=20, preco=10.0)
        oid = _ins_obra(conn)
        conn.commit()
        conn.close()
        r = post_form(client, f"/estoque/{eid}/saida",
                        data={"csrf_token": csrf_token, "quantidade": "5", "obra_id": str(oid)})
        assert r.status_code == 302
        conn = db.get_conn()
        assert _qtd(conn, eid) == 15.0
        m = conn.execute("SELECT obra_id,valor_total FROM estoque_movimentos "
                         "WHERE estoque_id=? ORDER BY id DESC", (eid,)).fetchone()
        conn.close()
        assert m["obra_id"] == oid and float(m["valor_total"]) == 50.0


# ── rota: saída de EPI exige funcionário + CA ───────────────────────
class TestSaidaEpiRoute:
    def test_recusa_sem_funcionario(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, produto="Capacete", epi=1, ca="CA-9", qtd=10)
        conn.commit()
        conn.close()
        r = post_form(client, f"/estoque/{eid}/saida", data={"csrf_token": csrf_token, "quantidade": "1"})
        assert r.status_code == 200
        conn = db.get_conn()
        assert _qtd(conn, eid) == 10.0
        conn.close()

    def test_recusa_epi_sem_ca(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, produto="Bota", epi=1, ca="", qtd=10)
        fid = _ins_func(conn)
        conn.commit()
        conn.close()
        r = post_form(client, f"/estoque/{eid}/saida",
                        data={"csrf_token": csrf_token, "quantidade": "1", "funcionario_id": str(fid)})
        assert r.status_code == 200  # EPI sem CA é bloqueado
        conn = db.get_conn()
        assert _qtd(conn, eid) == 10.0
        conn.close()

    def test_aceita_epi_com_funcionario(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, produto="Luva", epi=1, ca="CA-77", qtd=10)
        fid = _ins_func(conn)
        conn.commit()
        conn.close()
        r = post_form(client, f"/estoque/{eid}/saida",
                        data={"csrf_token": csrf_token, "quantidade": "2", "funcionario_id": str(fid)})
        assert r.status_code == 302
        conn = db.get_conn()
        m = conn.execute("SELECT funcionario_id,ca FROM estoque_movimentos "
                         "WHERE estoque_id=? ORDER BY id DESC", (eid,)).fetchone()
        conn.close()
        assert m["funcionario_id"] == fid and m["ca"] == "CA-77"


# ── rota: kit retirar exige obra ────────────────────────────────────
class TestKitObra:
    def _seed_kit(self, conn, qtd_item=2, estoque_qtd=10):
        eid = _ins_estoque(conn, qtd=estoque_qtd, preco=4.0)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KT", "KitT", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Estoque", eid, "Item", qtd_item))
        return eid, kid

    def test_recusa_sem_obra(self, client, csrf_token):
        conn = db.get_conn()
        _eid, kid = self._seed_kit(conn)
        fid = _ins_func(conn)
        conn.commit()
        # Delta, não contagem absoluta: robusto a retiradas pré-existentes no
        # data.db (quebrava ao rodar sobre um banco com dados reais).
        antes = conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0]
        conn.close()
        r = post_form(client, "/kits/retirar",
                        data={"csrf_token": csrf_token, "responsavel_id": str(fid), "kit_ids": str(kid)})
        assert r.status_code == 200
        conn = db.get_conn()
        # Sem obra → recusado → nenhuma retirada nova.
        assert conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0] == antes
        conn.close()

    def test_com_obra_grava_movimento(self, client, csrf_token):
        conn = db.get_conn()
        eid, kid = self._seed_kit(conn)
        fid = _ins_func(conn)
        oid = _ins_obra(conn, "ObraKit")
        conn.commit()
        antes = conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0]
        conn.close()
        r = post_form(client, "/kits/retirar",
                        data={"csrf_token": csrf_token, "responsavel_id": str(fid),
                              "kit_ids": str(kid), "obra_id": str(oid)})
        assert r.status_code == 302
        conn = db.get_conn()
        # Com obra → grava exatamente UMA retirada nova.
        assert conn.execute("SELECT COUNT(*) FROM kit_retiradas").fetchone()[0] == antes + 1
        m = conn.execute("SELECT obra_id FROM estoque_movimentos WHERE estoque_id=? "
                         "AND tipo='Saída' ORDER BY id DESC", (eid,)).fetchone()
        conn.close()
        assert m["obra_id"] == oid


# ── rota: novo pedido exige obra ────────────────────────────────────
class TestPedidoObra:
    _ITENS = {"item_nome[]": "X", "item_qtd[]": "1", "item_unidade[]": "UN", "item_tipo[]": "outro"}

    def test_recusa_sem_obra(self, client, csrf_token):
        data = {"csrf_token": csrf_token, "solicitante": "SemObra", **self._ITENS}
        r = post_form(client, "/pedidos/novo", data=data)
        assert r.status_code == 200  # re-render com erro
        conn = db.get_conn()
        assert conn.execute("SELECT COUNT(*) FROM pedidos WHERE solicitante='SemObra'").fetchone()[0] == 0
        conn.close()

    def test_com_obra_cria(self, client, csrf_token):
        conn = db.get_conn()
        oid = _ins_obra(conn, "ObraPedido")
        conn.commit()
        conn.close()
        data = {"csrf_token": csrf_token, "solicitante": "ComObra", "obra_id": str(oid), **self._ITENS}
        r = post_form(client, "/pedidos/novo", data=data)
        assert r.status_code == 302
        conn = db.get_conn()
        row = conn.execute("SELECT obra_id FROM pedidos WHERE solicitante='ComObra'").fetchone()
        conn.close()
        assert row and row["obra_id"] == oid


# ── telas de relatório (GET 200) ────────────────────────────────────
class TestViews:
    def test_centro_custo_lista(self, client):
        assert client.get("/centro-custo").status_code == 200

    def test_centro_custo_obra(self, client):
        conn = db.get_conn()
        oid = _ins_obra(conn, "ObraView")
        conn.commit()
        conn.close()
        assert client.get(f"/centro-custo/{oid}").status_code == 200

    def test_epi_lista(self, client):
        assert client.get("/epi").status_code == 200


# ── PDFs nota fiscal ────────────────────────────────────────────────
class TestPDFs:
    def test_build_nf_pdf_unit(self):
        pdf = build_nf_pdf(titulo="Teste", numero=1, data="01/01/2026",
                           dest_titulo="X", dest_linhas=["a"],
                           colunas=["Item", "Qtd"], linhas=[("Tinta", "2")],
                           total=("Total", "R$ 10,00"), assinaturas=["A", "B"])
        assert pdf[:4] == b"%PDF"

    def test_centro_custo_pdf(self, client):
        conn = db.get_conn()
        eid = _ins_estoque(conn, preco=10.0, qtd=20)
        oid = _ins_obra(conn, "ObraPDF")
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 2, "Obra", "", "u", obra_id=oid)
        conn.commit()
        conn.close()
        r = client.get(f"/centro-custo/{oid}/pdf")
        assert r.status_code == 200
        assert r.content_type.startswith("application/pdf")
        assert r.data[:4] == b"%PDF"

    def test_epi_ficha_pdf(self, client):
        conn = db.get_conn()
        eid = _ins_estoque(conn, produto="Luva", epi=1, ca="CA-1", qtd=10)
        fid = _ins_func(conn)
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 1, "EPI", "", "u", funcionario_id=fid)
        conn.commit()
        conn.close()
        r = client.get(f"/epi/ficha/{fid}/pdf")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"

    def test_documento_retirada_pdf(self, client):
        conn = db.get_conn()
        mid = conn.execute(
            "INSERT INTO movimentacoes (ferramenta_id,ferramenta_desc,origem,destino,"
            "responsavel_nome,data,status) VALUES (?,?,?,?,?,?,?)",
            (None, "Furadeira", "Almoxarifado", "Obra", "Resp", "2026-01-01", "Ativa")).lastrowid
        conn.commit()
        db.create_documento_retirada(conn, mid, "tester")
        conn.close()
        r = client.get(f"/documento/retirada/{mid}/pdf")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"

    def test_relatorio_kit_pdf(self, client):
        # A rota /relatorio/kit/<id>/pdf continua viva; monta o relatório via SQL
        # direto (o antigo helper create_relatorio_kit era código morto — sem
        # chamador em produção — e foi removido).
        import json as _json
        conn = db.get_conn()
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KR", "KitR", "Disponível")).lastrowid
        rid = conn.execute(
            "INSERT INTO kit_relatorios (kit_id,kit_nome,kit_codigo,obra,responsavel,"
            "data_saida,itens_json,emitido_por,timestamp) VALUES (?,?,?,?,?,?,?,?,?)",
            (kid, "KitR", "KR", "ObraK", "RespK", "2026-07-18",
             _json.dumps([{"item_nome": "Rolo", "quantidade": 2}]),
             "tester", "2026-07-18 10:00:00")).lastrowid
        conn.commit()
        conn.close()
        r = client.get(f"/relatorio/kit/{rid}/pdf")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"


# ── Fixes da revisão ultra (2026-06-24) ─────────────────────────────
class TestUltraReviewFixes:
    def test_epi_em_kit_bloqueado(self, conn):
        eid = _ins_estoque(conn, produto="Luva", epi=1, ca="CA-1")
        conn.commit()
        with pytest.raises(ValidationError):
            db.insert_kit(conn, {"codigo": "K", "nome": "KitEPI"},
                          [{"tipo": "Estoque", "item_id": eid, "item_nome": "Luva", "quantidade": 1}])

    def test_item_normal_em_kit_ok(self, conn):
        eid = _ins_estoque(conn, produto="Tinta", epi=0)
        conn.commit()
        db.insert_kit(conn, {"codigo": "K2", "nome": "KitOK"},
                      [{"tipo": "Estoque", "item_id": eid, "item_nome": "Tinta", "quantidade": 1}])
        assert conn.execute("SELECT COUNT(*) FROM kits WHERE nome='KitOK'").fetchone()[0] == 1

    def test_delete_funcionario_com_epi_fica_retido_cinco_anos(self, conn):
        eid = _ins_estoque(conn, produto="Bota", epi=1, ca="CA-2", qtd=10)
        fid = _ins_func(conn)
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 1, "EPI", "", "u", funcionario_id=fid)
        conn.commit()
        db.delete_funcionario(conn, fid)
        assert db.get_funcionario(conn, fid) == {}  # some da operação
        retido = db.get_funcionario_retido(conn, fid)
        assert retido["status"] == "Desligado"
        assert retido["excluido_em"] and retido["reter_ate"]
        assert db.get_epi_entregas(conn, fid)[0]["produto"] == "Bota"

    def test_delete_obra_com_custo_bloqueado(self, conn):
        eid = _ins_estoque(conn, qtd=10, preco=5.0)
        oid = _ins_obra(conn, "ObraDel")
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 2, "Obra", "", "u", obra_id=oid)
        conn.commit()
        with pytest.raises(ValidationError):
            db.delete_obra(conn, oid)  # tem custo lançado → bloqueado
        assert conn.execute("SELECT 1 FROM obras WHERE id=?", (oid,)).fetchone()  # obra preservada

    def test_delete_obra_sem_custo_ok(self, conn):
        oid = _ins_obra(conn, "ObraVazia")
        conn.commit()
        db.delete_obra(conn, oid)
        assert conn.execute("SELECT 1 FROM obras WHERE id=?", (oid,)).fetchone() is None

    def test_centro_custo_so_admin(self, client_user):
        tc, _csrf, _fid = client_user  # usuário não-admin
        assert tc.get("/centro-custo").status_code == 302  # bloqueado p/ não-admin

    def test_centro_custo_admin_ok(self, client):
        assert client.get("/centro-custo").status_code == 200


# ── Fixes do panorama (review do sistema inteiro, 2026-06-25) ────────
class TestPanoramaFixes:
    def test_aprovar_concede_minimo_privilegio(self, conn):
        db.insert_usuario_pendente(conn, "Novo Fulano", "novofulano", "Senha@2026Forte")
        pid = conn.execute("SELECT id FROM usuarios_pendentes WHERE username='novofulano'").fetchone()[0]
        assert db.aprovar_usuario_pendente(conn, pid) is True
        u = conn.execute("SELECT * FROM usuarios WHERE username='novofulano'").fetchone()
        for col in ("perm_estoque", "perm_obras", "perm_funcionarios", "perm_kits", "perm_cadastros"):
            assert u[col] == 0  # nasce SEM permissões

    def test_delete_estoque_bloqueado_em_kit(self, conn):
        eid = _ins_estoque(conn, qtd=10)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KB", "KitBlock", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Estoque", eid, "Item", 2))
        conn.commit()
        db.retirar_kit(conn, kid, None, "R", "user")  # status Em Campo
        with pytest.raises(ValidationError):
            db.delete_estoque(conn, eid)
        assert conn.execute("SELECT 1 FROM estoque WHERE id=?", (eid,)).fetchone()  # preservado

    def test_delete_estoque_preserva_movimentos(self, conn):
        eid = _ins_estoque(conn, qtd=10, preco=5.0)
        oid = _ins_obra(conn, "ObraMov")
        conn.commit()
        db.registrar_saida_estoque(conn, eid, 2, "Obra", "", "u", obra_id=oid)
        conn.commit()
        db.delete_estoque(conn, eid)
        assert conn.execute("SELECT 1 FROM estoque WHERE id=?", (eid,)).fetchone() is None
        assert conn.execute("SELECT COUNT(*) FROM estoque_movimentos WHERE estoque_id=?",
                            (eid,)).fetchone()[0] == 1  # histórico preservado

    def test_devolucao_reconcilia_faltou(self, conn):
        eid = _ins_estoque(conn, qtd=10)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KR", "KitRec", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Estoque", eid, "Item", 3))
        conn.commit()
        rid, _ = db.retirar_kit(conn, kid, None, "R", "user")  # saiu 3 → estoque 7
        db.registrar_devolucao_kit(
            conn, rid, [{"item_id": eid, "qtd_ok": 1, "qtd_faltou": 0, "qtd_quebrou": 0, "qtd_perdeu": 0}],
            "admin", aprovado=True)
        itens = db.get_kit_retirada(conn, rid).get("devolucao") or []
        item = [i for i in itens if i.get("item_id") == eid][0]
        assert float(item["qtd_faltou"]) == 2.0   # 2 não declaradas viraram faltou
        assert _qtd(conn, eid) == 8.0              # voltou 1 ao estoque

    def test_update_usuario_grava_funcionario(self, conn):
        fid = _ins_func(conn)
        conn.commit()
        db.insert_usuario(conn, {"username": "liga", "nome": "Liga",
                                 "senha": "Senha@2026Forte", "role": "user", "ativo": 1})
        uid = conn.execute("SELECT id FROM usuarios WHERE username='liga'").fetchone()[0]
        db.update_usuario(conn, uid, {"nome": "Liga", "role": "user", "ativo": "1",
                                      "funcionario_id": str(fid)})
        got = conn.execute("SELECT funcionario_id FROM usuarios WHERE id=?", (uid,)).fetchone()[0]
        assert int(got) == fid

    def test_setup_so_admin(self, client_user):
        tc, _csrf, _fid = client_user
        assert tc.get("/setup").status_code == 302  # não-admin bloqueado

    def test_idempotencia_kit_retirar(self, client, csrf_token):
        conn = db.get_conn()
        eid = _ins_estoque(conn, qtd=10)
        kid = conn.execute("INSERT INTO kits (codigo,nome,status) VALUES (?,?,?)",
                           ("KI", "KitIdem", "Disponível")).lastrowid
        conn.execute("INSERT INTO kit_itens (kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,?,?,?,?)",
                     (kid, "Estoque", eid, "Item", 2))
        fid = _ins_func(conn)
        oid = _ins_obra(conn, "ObraIdem")
        conn.commit()
        conn.close()
        data = {"csrf_token": csrf_token, "form_token": "tok-fixo-123",
                "responsavel_id": str(fid), "kit_ids": str(kid), "obra_id": str(oid)}
        data = form_data(client, "/kits/retirar", data)
        assert client.post("/kits/retirar", data=data).status_code == 302
        assert client.post("/kits/retirar", data=dict(data)).status_code == 302  # mesmo token → ignorado
        conn = db.get_conn()
        n = conn.execute("SELECT COUNT(*) FROM kit_retiradas WHERE kit_id=?", (kid,)).fetchone()[0]
        q = _qtd(conn, eid)
        conn.close()
        assert n == 1     # só uma retirada
        assert q == 8.0   # debitou 2 uma única vez
