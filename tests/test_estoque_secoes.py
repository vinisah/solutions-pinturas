"""Estoque separado em materiais, EPI e Uniformes."""
from tests.forms import post_form
import datetime

import pytest

import database as db
from exceptions import ValidationError


def _item_id(conn, produto):
    return conn.execute("SELECT id FROM estoque WHERE produto=?", (produto,)).fetchone()[0]


def _funcionario(conn, nome="FUNC ENTREGA"):
    cur = conn.execute(
        "INSERT INTO funcionarios(nome,funcao,status) VALUES (?,?,?)",
        (nome, "Pintor", "Ativo"),
    )
    conn.commit()
    return cur.lastrowid


class TestClassificacao:
    def test_epi_exige_ca_no_cadastro(self, conn):
        with pytest.raises(ValidationError, match="Informe o CA"):
            db.insert_estoque(conn, {
                "produto": "Capacete", "tipo_item": "EPI", "quantidade": "2"
            })

    def test_uniforme_exige_tamanho_no_cadastro(self, conn):
        with pytest.raises(ValidationError, match="tamanho"):
            db.insert_estoque(conn, {
                "produto": "Camiseta", "tipo_item": "Uniforme", "quantidade": "2"
            })

    def test_listas_ficam_separadas(self, conn):
        db.insert_estoque(conn, {
            "produto": "Tinta", "tipo_item": "Estoque", "categoria": "Tinta"
        })
        db.insert_estoque(conn, {
            "produto": "Luva", "tipo_item": "EPI", "ca": "CA-123"
        })
        db.insert_estoque(conn, {
            "produto": "Calça", "tipo_item": "Uniforme", "tamanho": "M"
        })
        gerais = {i["produto"] for i in db.get_estoque(conn, tipo_item="Estoque")}
        epis = {i["produto"] for i in db.get_estoque(conn, tipo_item="EPI")}
        uniformes = {i["produto"] for i in db.get_estoque(conn, tipo_item="Uniforme")}
        assert "Tinta" in gerais and "Tinta" not in epis | uniformes
        assert "Luva" in epis and "Luva" not in gerais | uniformes
        assert "Calça" in uniformes and "Calça" not in gerais | epis


class TestEntregasPessoais:
    def test_uniforme_so_sai_para_funcionario_e_grava_snapshot(self, conn):
        db.insert_estoque(conn, {
            "produto": "Camiseta", "tipo_item": "Uniforme", "tamanho": "G",
            "quantidade": "5", "unidade": "UN",
        })
        iid = _item_id(conn, "Camiseta")
        ok, msg = db.registrar_saida_estoque(conn, iid, 1, "Uniforme", "", "admin")
        assert not ok and "funcionário" in msg

        fid = _funcionario(conn)
        ok, msg = db.registrar_saida_estoque(
            conn, iid, 1, "Uniforme", "", "admin", funcionario_id=fid
        )
        assert ok and msg == ""
        mov = conn.execute(
            "SELECT item_tipo,item_tamanho,funcionario_nome,funcionario_funcao "
            "FROM estoque_movimentos WHERE estoque_id=? AND tipo='Saída'", (iid,)
        ).fetchone()
        assert tuple(mov) == ("Uniforme", "G", "FUNC ENTREGA", "Pintor")

    def test_epi_exige_funcionario_ativo_na_camada_de_dados(self, conn):
        db.insert_estoque(conn, {
            "produto": "Óculos", "tipo_item": "EPI", "ca": "CA-9", "quantidade": "3"
        })
        iid = _item_id(conn, "Óculos")
        ok, msg = db.registrar_saida_estoque(conn, iid, 1, "EPI", "", "admin")
        assert not ok and "funcionário" in msg

    def test_desligado_some_da_operacao_mas_ficha_fica_cinco_anos(self, conn):
        db.insert_estoque(conn, {
            "produto": "Protetor", "tipo_item": "EPI", "ca": "CA-55", "quantidade": "4"
        })
        iid = _item_id(conn, "Protetor")
        fid = _funcionario(conn, "FUNC HISTÓRICO")
        assert db.registrar_saida_estoque(
            conn, iid, 1, "EPI", "", "admin", funcionario_id=fid
        )[0]

        db.delete_funcionario(conn, fid, "admin")
        assert db.get_funcionario(conn, fid) == {}
        retido = db.get_funcionario_retido(conn, fid)
        assert retido["nome"] == "FUNC HISTÓRICO"
        esperado = datetime.date.today().replace(year=datetime.date.today().year + 5)
        assert retido["reter_ate"] == esperado.isoformat()
        assert db.get_epi_entregas(conn, fid)[0]["funcionario_nome"] == "FUNC HISTÓRICO"
        ficha = next(f for f in db.get_funcionarios_com_epi(conn)
                     if f["funcionario_id"] == fid)
        assert ficha["funcionario_nome"] == "FUNC HISTÓRICO"
        assert ficha["excluido_em"]


class TestRotasSeparadas:
    @pytest.mark.parametrize("url,texto", [
        ("/estoque", "Materiais e insumos gerais"),
        ("/estoque/epis", "Equipamentos de proteção"),
        ("/estoque/uniformes", "Peças controladas por tamanho"),
    ])
    def test_paginas(self, client, url, texto):
        resposta = client.get(url)
        assert resposta.status_code == 200
        assert texto.encode("utf-8") in resposta.data

    def test_saida_uniforme_exige_funcionario_e_volta_para_uniformes(
        self, client, csrf_token
    ):
        conn = db.get_conn()
        db.insert_estoque(conn, {
            "produto": "Jaleco rota", "tipo_item": "Uniforme", "tamanho": "GG",
            "quantidade": "2",
        })
        iid = _item_id(conn, "Jaleco rota")
        fid = _funcionario(conn, "FUNC ROTA UNIFORME")
        conn.close()

        recusada = post_form(client, f"/estoque/{iid}/saida", data={
            "csrf_token": csrf_token, "quantidade": "1", "funcionario_id": "",
        })
        assert recusada.status_code == 200
        assert "Selecione o funcionário".encode("utf-8") in recusada.data

        aceita = post_form(client, f"/estoque/{iid}/saida", data={
            "csrf_token": csrf_token, "quantidade": "1", "funcionario_id": str(fid),
        })
        assert aceita.status_code == 302
        assert aceita.headers["Location"].endswith("/estoque/uniformes")
