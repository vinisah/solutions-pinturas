"""Regressão de segurança — acesso/sessão (pentest SEC-05/06)."""
import database as db
from tests.forms import post_form


class TestSEC05_PedidosPermissao:
    def test_viewer_nao_cria_pedido(self, client_viewer):
        tc, csrf = client_viewer  # só perm_visualizacao (sem estoque)
        r = tc.post("/pedidos/novo", data={
            "csrf_token": csrf, "solicitante": "Hacker",
            "item_nome[]": "Item", "item_qtd[]": "1", "item_unidade[]": "UN", "item_tipo[]": "outro"})
        assert r.status_code == 302  # sem perm 'estoque' → bloqueado
        conn = db.get_conn()
        cnt = conn.execute("SELECT COUNT(*) FROM pedidos WHERE solicitante='Hacker'").fetchone()[0]
        conn.close()
        assert cnt == 0

    def test_user_com_estoque_acessa(self, client_user):
        tc, _csrf, _fid = client_user
        assert tc.get("/pedidos").status_code == 200


class TestSEC06_SessaoSegueEstadoAtual:
    def test_desativar_conta_encerra_sessao(self, client_user):
        tc, _csrf, _fid = client_user
        assert tc.get("/pedidos").status_code == 200  # sessão ativa
        conn = db.get_conn()
        conn.execute("UPDATE usuarios SET ativo=0 WHERE username='comum'")
        conn.commit()
        conn.close()
        r = tc.get("/pedidos")  # próxima request
        assert r.status_code == 302
        assert "/login" in r.headers.get("Location", "")

    def test_admin_editar_proprio_usuario_nao_desloga(self, client, csrf_token):
        conn = db.get_conn()
        aid = conn.execute("SELECT id FROM usuarios WHERE username='admin'").fetchone()[0]
        conn.close()
        resposta = post_form(client, f"/setup/usuarios/editar/{aid}", data={
            "csrf_token": csrf_token, "nome": "Administrador", "role": "admin", "ativo": "1"})
        assert resposta.status_code == 302
        # após salvar o PRÓPRIO usuário, segue logado (rota admin → 200, não 302/login)
        r = client.get("/setup")
        assert r.status_code == 200

    def test_remover_permissao_reflete_na_hora(self, client_user):
        tc, csrf, _fid = client_user
        assert tc.get("/pedidos").status_code == 200
        conn = db.get_conn()
        conn.execute("UPDATE usuarios SET perm_estoque=0 WHERE username='comum'")
        conn.commit()
        conn.close()
        # Mutação exige perm 'estoque' (não basta visualização) → agora nega.
        r = tc.post("/pedidos/novo", data={
            "csrf_token": csrf, "solicitante": "Z",
            "item_nome[]": "I", "item_qtd[]": "1", "item_unidade[]": "UN", "item_tipo[]": "outro"})
        assert r.status_code == 302
        conn = db.get_conn()
        cnt = conn.execute("SELECT COUNT(*) FROM pedidos WHERE solicitante='Z'").fetchone()[0]
        conn.close()
        assert cnt == 0
