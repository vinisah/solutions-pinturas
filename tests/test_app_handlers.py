"""Testes de integração para _delete_handler e _estoque_movimento_handler.
Usa Flask test client + DB temp.
"""
from tests.forms import post_form
import pytest


class TestEstoqueMovimentoHandler:
    def _seed_estoque(self, client, csrf_token):
        post_form(client, "/estoque/novo", data={
            "csrf_token": csrf_token,
            "produto": "MovTest", "categoria": "Tinta", "unidade": "L",
            "quantidade": "10", "estoque_min": "2", "preco_unit": "30",
            "fornecedor": "X", "observacoes": "",
        })
        # Importa db dentro porque DB_PATH foi patchado pelo fixture
        import database as db
        conn = db.get_conn()
        row = conn.execute("SELECT id FROM estoque WHERE produto='MovTest'").fetchone()
        conn.close()
        return row["id"] if row else None

    def test_entrada_qtd_zero_rejeitada(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token)
        assert eid is not None
        response = post_form(client, f"/estoque/{eid}/entrada", data={
            "csrf_token": csrf_token, "quantidade": "0", "origem": "Compra",
        }, follow_redirects=True)
        assert response.status_code == 200
        # Mensagem de erro deve aparecer (em pt-BR)
        assert "maior que zero".encode("utf-8") in response.data

    def test_saida_qtd_negativa_rejeitada(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token)
        response = post_form(client, f"/estoque/{eid}/saida", data={
            "csrf_token": csrf_token, "quantidade": "-5", "destino": "Obra",
        }, follow_redirects=True)
        assert response.status_code == 200
        assert "maior que zero".encode("utf-8") in response.data

    def test_entrada_valida_redireciona(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token)
        response = post_form(client, f"/estoque/{eid}/entrada", data={
            "csrf_token": csrf_token, "quantidade": "5", "origem": "Compra",
        })
        # Sucesso = redirect 302
        assert response.status_code == 302

    def test_saida_maior_que_disponivel_falha(self, client, csrf_token):
        eid = self._seed_estoque(client, csrf_token)
        # Obra é obrigatória na saída — sem ela, o handler bloqueia antes de checar
        # estoque. Passa uma obra válida para alcançar a verificação de insuficiente.
        import database as db
        conn = db.get_conn()
        oid = conn.execute("INSERT INTO obras (nome,status) VALUES (?,?)",
                           ("ObraSaida", "Em Andamento")).lastrowid
        conn.commit()
        conn.close()
        response = post_form(client, f"/estoque/{eid}/saida", data={
            "csrf_token": csrf_token, "quantidade": "99999", "obra_id": str(oid),
        }, follow_redirects=True)
        assert response.status_code == 200
        assert b"insuficiente" in response.data.lower() or b"Insuficiente" in response.data


class TestDeleteHandler:
    def _seed_funcionario(self, client, csrf_token, nome="DelTest Func"):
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

    def test_delete_funcionario_existente(self, client, csrf_token):
        fid = self._seed_funcionario(client, csrf_token, "FuncToDelete")
        assert fid is not None
        response = post_form(client,f"/funcionarios/excluir/{fid}", data={
            "csrf_token": csrf_token,
        }, follow_redirects=True)
        assert response.status_code == 200
        # Verifica via DB (não via HTML — pode aparecer no flash de sucesso)
        import database as db
        conn = db.get_conn()
        row = conn.execute("SELECT id FROM funcionarios WHERE id=?", (fid,)).fetchone()
        conn.close()
        assert row is None

    def test_delete_funcionario_inexistente_redireciona(self, client, csrf_token):
        # ID gigante e improvável
        response = client.post("/funcionarios/excluir/999999", data={
            "csrf_token": csrf_token,
        }, follow_redirects=True)
        assert response.status_code == 200
        # Não deve quebrar; deve mostrar mensagem warning
        assert "não encontrado".encode("utf-8") in response.data
