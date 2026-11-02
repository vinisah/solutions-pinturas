"""Cobertura parametrizada de todas rotas GET autenticadas.

Estratégia: cliente admin (todas permissões), GET cada rota, valida
status 200/302/404 e que app não levantou exception.
"""
from tests.forms import post_form
import pytest

# Rotas GET que devem retornar 200 com admin logado
ROTAS_OK = [
    "/",
    "/ferramentas",
    "/ferramentas/categorias",
    "/ferramentas/marcas",
    "/ferramentas/nova",
    "/estoque",
    "/estoque/novo",
    "/obras",
    "/obras/nova",
    "/funcionarios",
    "/funcionarios/novo",
    "/movimentacoes",
    "/movimentacoes/nova",
    "/kits",
    "/kits/retirar",
    "/kits/movimentacoes",
    "/cadastros/kits",
    "/cadastros/kits/novo",
    "/documentos",
    "/manutencoes",
    "/relatorios",
    "/cadastros",
    "/admin/lixeira",
    "/setup",
    "/pedidos",
    "/pedidos/novo",
    "/analise-funcionarios",
    "/login",   # redireciona se logado
    # APIs
    "/api/ferramentas",
    "/api/estoque",
    "/api/notificacoes",
    "/api/dashboard/movs-por-mes",
    "/api/search?q=ab",
    "/api/search?q=",      # query vazia retorna {results: []}
    "/api/pedidos/buscar_item",
    # Exports CSV
    "/exportar/ferramentas",
    "/exportar/estoque",
    "/exportar/obras",
    "/exportar/funcionarios",
    "/exportar/movimentacoes",
    "/exportar/pedidos",
]


@pytest.mark.parametrize("rota", ROTAS_OK)
def test_get_rota_admin(client, rota):
    response = client.get(rota)
    assert response.status_code in (200, 302), (
        f"{rota} retornou {response.status_code}: {response.data[:100]}"
    )


# Rotas com :id dinâmico — exigem fixtures que criem entidades
class TestRotasComId:
    def _seed_ferramenta(self, client, csrf_token):
        import database as db
        conn = db.get_conn()
        # Garante categoria existente
        cat_existente = conn.execute(
            "SELECT nome FROM categorias_ferramenta LIMIT 1"
        ).fetchone()
        cat = cat_existente["nome"] if cat_existente else "Lixadeira Elétrica"
        if not cat_existente:
            db.insert_categoria_ferramenta(conn, cat)
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        row = conn.execute(
            "SELECT id FROM ferramentas WHERE tipo=? ORDER BY id DESC LIMIT 1",
            (cat,)
        ).fetchone()
        conn.close()
        return row["id"]

    def _seed_estoque(self, client, csrf_token, produto="ItemTest"):
        post_form(client, "/estoque/novo", data={
            "csrf_token": csrf_token, "produto": produto, "categoria": "Tinta",
            "unidade": "L", "quantidade": "10", "estoque_min": "2",
            "preco_unit": "30", "fornecedor": "X", "observacoes": "",
        })
        import database as db
        conn = db.get_conn()
        row = conn.execute("SELECT id FROM estoque WHERE produto=?", (produto,)).fetchone()
        conn.close()
        return row["id"] if row else None

    def _seed_obra(self, client, csrf_token, nome="ObraGetTest"):
        post_form(client, "/obras/nova", data={
            "csrf_token": csrf_token, "nome": nome, "cliente": "C", "endereco": "E",
            "status": "Em Andamento", "data_inicio": "2026-01-01", "data_fim": "",
            "valor": "1000", "equipe": "", "observacoes": "",
        })
        import database as db
        conn = db.get_conn()
        row = conn.execute("SELECT id FROM obras WHERE nome=?", (nome,)).fetchone()
        conn.close()
        return row["id"] if row else None

    def _seed_funcionario(self, client, csrf_token, nome="FuncGetTest"):
        post_form(client, "/funcionarios/novo", data={
            "csrf_token": csrf_token, "nome": nome, "funcao": "Pintor",
            "telefone": "1234", "email": "", "status": "Ativo",
            "data_admissao": "", "observacoes": "",
        })
        import database as db
        conn = db.get_conn()
        row = conn.execute("SELECT id FROM funcionarios WHERE nome=?", (nome,)).fetchone()
        conn.close()
        return row["id"] if row else None

    def test_get_ferramenta_editar(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/ferramentas/editar/{fid}")
        assert response.status_code == 200

    def test_get_componentes_ver(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/ferramentas/{fid}/componentes")
        assert response.status_code == 200

    def test_get_componente_novo(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/ferramentas/{fid}/componentes/novo")
        assert response.status_code == 200

    def test_get_manutencao_nova(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/ferramentas/{fid}/manutencao/nova")
        assert response.status_code == 200

    def test_get_estoque_editar(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token)
        response = client.get(f"/estoque/editar/{eid}")
        assert response.status_code == 200

    def test_get_estoque_entrada(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token, "EntradaItem")
        response = client.get(f"/estoque/{eid}/entrada")
        assert response.status_code == 200

    def test_get_estoque_saida(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token, "SaidaItem")
        response = client.get(f"/estoque/{eid}/saida")
        assert response.status_code == 200

    def test_get_estoque_historico(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token, "HistItem")
        response = client.get(f"/estoque/{eid}/historico")
        assert response.status_code == 200

    def test_get_obra_editar(self, client, csrf_token):
        oid = self._seed_obra(client, csrf_token)
        response = client.get(f"/obras/editar/{oid}")
        assert response.status_code == 200

    def test_get_funcionario_editar(self, client, csrf_token):
        fid = self._seed_funcionario(client, csrf_token)
        response = client.get(f"/funcionarios/editar/{fid}")
        assert response.status_code == 200

    def test_get_api_ferramenta_historico(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/api/ferramenta/{fid}/historico")
        assert response.status_code == 200

    def test_get_api_ferramenta_local(self, client, csrf_token):
        fid = self._seed_ferramenta(client, csrf_token)
        response = client.get(f"/api/ferramenta/{fid}/local")
        assert response.status_code == 200

    def test_get_api_ferramenta_local_404(self, client):
        response = client.get("/api/ferramenta/9999999/local")
        assert response.status_code == 404

    def test_get_api_estoque_historico(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token, "ApiHistItem")
        response = client.get(f"/api/estoque/{eid}/historico")
        assert response.status_code == 200

    def test_get_setup_usuario_novo(self, client):
        response = client.get("/setup/usuarios/novo")
        assert response.status_code == 200

    def test_get_setup_usuario_editar(self, client):
        # admin (id=1) sempre existe
        response = client.get("/setup/usuarios/editar/1")
        assert response.status_code == 200

    def test_get_setup_usuario_editar_inexistente(self, client):
        response = client.get("/setup/usuarios/editar/9999999")
        # redireciona para setup
        assert response.status_code in (200, 302)

    def test_get_registro(self, client_anon):
        response = client_anon.get("/registro")
        assert response.status_code == 200


# Anon: rotas protegidas redirecionam para login
@pytest.mark.parametrize("rota", [
    "/", "/ferramentas", "/estoque", "/obras", "/funcionarios",
    "/movimentacoes", "/kits", "/pedidos", "/setup", "/cadastros",
    "/api/ferramentas", "/api/estoque", "/exportar/ferramentas",
])
def test_anon_redireciona(client_anon, rota):
    response = client_anon.get(rota)
    # 302 → login OR 401 para API com header XHR
    assert response.status_code in (302, 401)
