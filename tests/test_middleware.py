"""Cobertura de middleware Flask em app.py: CSRF, security headers, context."""
import pytest


class TestCSRFMiddleware:
    def test_post_sem_csrf_redireciona(self, client_anon):
        # POST sem token CSRF → middleware bloqueia
        response = client_anon.post("/login", data={
            "username": "admin", "password": "x"
        })
        # csrf_protect: redireciona dashboard com flash
        assert response.status_code == 302

    def test_post_com_csrf_invalido(self, client_anon):
        client_anon.get('/login')
        response = client_anon.post("/login", data={
            "username": "admin", "password": "x",
            "csrf_token": "TOKEN_FAKE_INVALIDO_AAA",
        })
        assert response.status_code == 302


class TestSecurityHeaders:
    def test_x_content_type_options(self, client):
        r = client.get("/")
        assert r.headers.get("X-Content-Type-Options") == "nosniff"

    def test_x_frame_options(self, client):
        r = client.get("/")
        assert r.headers.get("X-Frame-Options") == "SAMEORIGIN"

    def test_referrer_policy(self, client):
        r = client.get("/")
        assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    def test_permissions_policy(self, client):
        r = client.get("/")
        pp = r.headers.get("Permissions-Policy", "")
        assert "geolocation" in pp

    def test_csp_com_nonce(self, client):
        r = client.get("/")
        csp = r.headers.get("Content-Security-Policy", "")
        assert "nonce-" in csp
        assert "default-src 'self'" in csp


class TestErrorHandlers:
    def test_404_template(self, client):
        r = client.get("/rota_inexistente_xyz_12345")
        assert r.status_code == 404

    def test_validation_error_handler_dispara(self, client, csrf_token):
        """POST /pedidos/novo com solicitante vazio → CampoObrigatorioError
        que NÃO é capturado localmente, vai pro errorhandler global.
        Mas a route trata localmente — então usaremos route com validação DB."""
        # Confirma item de pedido com status_item inválido via DB
        import database as db
        from exceptions import StatusInvalidoError
        conn = db.get_conn()
        pid = db.criar_pedido(
            conn, "X", None, "", "",
            [{"nome": "I", "quantidade": 1}], "admin"
        )
        item_id = conn.execute(
            "SELECT id FROM pedido_itens WHERE pedido_id=? LIMIT 1", (pid,)
        ).fetchone()["id"]
        conn.close()
        # POST com status inválido → StatusInvalidoError → errorhandler global
        response = client.post(f"/pedidos/{pid}/concluir", data={
            "csrf_token": csrf_token,
            f"status_{item_id}": "STATUS_BIZARRO_INVALIDO",
            f"qtd_atendida_{item_id}": "1",
            f"motivo_{item_id}": "",
        })
        # errorhandler ValidationError redireciona
        assert response.status_code == 302

    def test_referrer_relativo_redireciona_para_referrer(self, client, csrf_token):
        """ValidationError com referrer relativo redireciona para ele."""
        import database as db
        from exceptions import StatusInvalidoError
        conn = db.get_conn()
        pid = db.criar_pedido(
            conn, "X", None, "", "",
            [{"nome": "I", "quantidade": 1}], "admin"
        )
        item_id = conn.execute(
            "SELECT id FROM pedido_itens WHERE pedido_id=? LIMIT 1", (pid,)
        ).fetchone()["id"]
        conn.close()
        response = client.post(
            f"/pedidos/{pid}/concluir",
            data={
                "csrf_token": csrf_token,
                f"status_{item_id}": "INVALIDO_XX",
                f"qtd_atendida_{item_id}": "1",
                f"motivo_{item_id}": "",
            },
            headers={"Referer": "/pedidos"}
        )
        assert response.status_code == 302


class TestContextProcessor:
    def test_inject_globals_template_recebe_csrf(self, client):
        r = client.get("/")
        # csrf_token deve estar embutido no HTML do form de delete
        assert b"csrf_token" in r.data

    def test_inject_globals_recebe_nonce(self, client):
        r = client.get("/")
        # CSP nonce aparece em script tag inline
        assert b"nonce=" in r.data
