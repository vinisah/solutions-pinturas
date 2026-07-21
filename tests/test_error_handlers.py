"""Testes para error handlers (404, 500, NotFoundError, ValidationError)."""
import pytest


class Test404:
    def test_rota_inexistente_retorna_404(self, client):
        response = client.get("/rota_inexistente_xyz_abc")
        assert response.status_code == 404

    def test_404_renderiza_template(self, client):
        response = client.get("/rota_inexistente_xyz_abc")
        assert b"404" in response.data or "encontrad".encode("utf-8") in response.data


class TestDomainErrorHandlers:
    def test_validation_error_em_pedido_redireciona_com_flash(self, client, csrf_token):
        # Pedido sem solicitante → CampoObrigatorioError (subclasse de ValidationError)
        response = client.post("/pedidos/novo", data={
            "csrf_token": csrf_token,
            "solicitante": "",
            "obra": "",
            "observacoes": "",
            "item_nome[]": ["X"],
            "item_qtd[]": ["1"],
            "item_unidade[]": ["UN"],
            "item_tipo[]": ["outro"],
            "item_id[]": [""],
        }, follow_redirects=True)
        # 200 após follow_redirects = não quebrou
        assert response.status_code == 200
        # Mensagem flash deve aparecer (a view trata o caso "solicitante vazio"
        # antes da exceção, então pode ser flash error genérico)
        assert b"solicitante" in response.data.lower() or "Informe".encode("utf-8") in response.data


class TestRotaProtegida:
    def test_rota_sem_login_redireciona(self, client_anon):
        response = client_anon.get("/ferramentas")
        # Deve redirecionar para login (302)
        assert response.status_code == 302
