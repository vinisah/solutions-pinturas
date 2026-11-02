"""Testes de permissão: delete admin-only, visualização read-only, preços, own-profile."""
from tests.forms import post_form
import database as db


def _seed_estoque_db(produto="PermEst", qtd=10):
    conn = db.get_conn()
    eid = conn.execute(
        "INSERT INTO estoque (produto, categoria, unidade, quantidade, estoque_min, preco_unit) "
        "VALUES (?,?,?,?,?,?)", (produto, "Tinta", "UN", qtd, 0, 30)
    ).lastrowid
    conn.commit(); conn.close()
    return eid


class TestVisualizacao:
    def test_user_com_visualizacao_ve_estoque(self, client_user):
        tc, csrf, fid = client_user
        assert tc.get("/estoque").status_code == 200

    def test_user_com_visualizacao_ve_ferramentas(self, client_user):
        tc, csrf, fid = client_user
        assert tc.get("/ferramentas").status_code == 200

    def test_user_sem_perm_obras_nao_acessa(self, client_user):
        tc, csrf, fid = client_user
        # user comum não tem perm_obras → redireciona (302) para dashboard
        assert tc.get("/obras").status_code == 302

    def test_dashboard_nao_vaza_custos_de_manutencao_sem_permissao(self, client_user):
        tc, _csrf, _fid = client_user
        conn = db.get_conn()
        cat = conn.execute("SELECT nome FROM categorias_ferramenta LIMIT 1").fetchone()[0]
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        fer = conn.execute(
            "SELECT id, tipo, numero_tipo FROM ferramentas WHERE tipo=? "
            "ORDER BY id DESC LIMIT 1", (cat,)
        ).fetchone()
        label = f"{fer['tipo']} {fer['numero_tipo']}"
        db.insert_manutencao(conn, {"ferramenta_id": fer["id"]})
        mid = conn.execute(
            "SELECT id FROM manutencoes WHERE ferramenta_id=?", (fer["id"],)
        ).fetchone()["id"]
        db.concluir_manutencao(conn, mid, {
            "descricao": "Serviço Confidencial",
            "responsavel": "Oficina Confidencial",
            "custo": "9876.54",
        })
        conn.close()

        html = tc.get("/").get_data(as_text=True)
        assert "Custo em " not in html
        assert label not in html
        assert "R$ 9.876,54" not in html


class TestDeleteAdminOnly:
    def test_user_nao_exclui_estoque(self, client_user):
        tc, csrf, fid = client_user
        eid = _seed_estoque_db("NaoExcluir", 5)
        r = post_form(tc, f"/estoque/excluir/{eid}", data={"csrf_token": csrf})
        assert r.status_code == 302  # admin_required → redirect
        conn = db.get_conn()
        row = conn.execute("SELECT 1 FROM estoque WHERE id=?", (eid,)).fetchone()
        conn.close()
        assert row is not None  # NÃO excluído

    def test_user_nao_exclui_obra(self, client_user):
        tc, csrf, fid = client_user
        conn = db.get_conn()
        oid = conn.execute(
            "INSERT INTO obras (nome, status, data_inicio) VALUES ('O','Em Andamento','2026-01-01')"
        ).lastrowid
        conn.commit(); conn.close()
        r = tc.post(f"/obras/excluir/{oid}", data={"csrf_token": csrf})
        assert r.status_code == 302
        conn = db.get_conn()
        row = conn.execute("SELECT 1 FROM obras WHERE id=?", (oid,)).fetchone()
        conn.close()
        assert row is not None

    def test_admin_exclui_estoque(self, client, csrf_token):
        eid = _seed_estoque_db("AdminExclui", 5)
        r = post_form(client, f"/estoque/excluir/{eid}", data={"csrf_token": csrf_token})
        assert r.status_code == 302
        conn = db.get_conn()
        row = conn.execute("SELECT 1 FROM estoque WHERE id=?", (eid,)).fetchone()
        conn.close()
        assert row is None  # admin excluiu


class TestMovimentacaoOwnProfile:
    def test_user_movimenta_proprio_nome(self, client_user):
        tc, csrf, fid = client_user
        conn = db.get_conn()
        cat = conn.execute("SELECT nome FROM categorias_ferramenta LIMIT 1").fetchone()
        cat = cat[0] if cat else None
        if not cat:
            db.insert_categoria_ferramenta(conn, "CatPerm"); cat = "CatPerm"
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        fer = conn.execute("SELECT id FROM ferramentas WHERE tipo=? ORDER BY id DESC LIMIT 1", (cat,)).fetchone()[0]
        conn.close()
        # tenta forjar responsavel_id de outro — rota deve sobrescrever c/ próprio
        r = post_form(tc, "/movimentacoes/nova", data={
            "csrf_token": csrf, "ferramenta_id": str(fer),
            "origem": "Depósito", "destino": "Obra X", "data": "2026-05-01",
            "responsavel_id": "999999",
        })
        assert r.status_code == 302
        conn = db.get_conn()
        mov = conn.execute("SELECT responsavel_id FROM movimentacoes ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        assert mov[0] == fid  # forçado ao próprio, não 999999


class TestPrecoOculto:
    def test_estoque_sem_preco_para_user(self, client_user):
        tc, csrf, fid = client_user
        _seed_estoque_db("ProdPreco", 5)
        html = tc.get("/estoque").get_data(as_text=True)
        assert "R$" not in html

    def test_estoque_com_preco_para_admin(self, client, csrf_token):
        _seed_estoque_db("ProdPrecoAdmin", 5)
        html = client.get("/estoque").get_data(as_text=True)
        assert "R$" in html
