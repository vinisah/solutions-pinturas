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

    def test_validation_error_handler_dispara(self, client, monkeypatch):
        """Erro não tratado pela rota deve chegar ao handler global."""
        from exceptions import ValidationError
        def falhar():
            raise ValidationError("Falha de validação controlada")
        monkeypatch.setitem(client.application.view_functions, 'dashboard', falhar)
        response = client.get('/')
        assert response.status_code == 302
        assert response.headers['Location'] == '/'
        with client.session_transaction() as sess:
            assert ('error', 'Falha de validação controlada') in sess['_flashes']

    @pytest.mark.parametrize('referer,destino', [
        ('/pedidos', '/pedidos'),
        ('https://externo.example/pedidos', '/'),
        ('//externo.example/pedidos', '/'),
    ])
    def test_referrer_do_handler_global(self, client, monkeypatch, referer, destino):
        """O handler usa caminho local e recusa destino externo."""
        from exceptions import ValidationError
        def falhar():
            raise ValidationError("Falha de validação controlada")
        monkeypatch.setitem(client.application.view_functions, 'dashboard', falhar)
        response = client.get('/', headers={'Referer': referer})
        assert response.status_code == 302
        assert response.headers['Location'] == destino


class TestContextProcessor:
    def test_inject_globals_template_recebe_csrf(self, client):
        r = client.get("/")
        # csrf_token deve estar embutido no HTML do form de delete
        assert b"csrf_token" in r.data

    def test_inject_globals_recebe_nonce(self, client):
        r = client.get("/")
        # CSP nonce aparece em script tag inline
        assert b"nonce=" in r.data
