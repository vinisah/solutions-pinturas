"""Cobertura de branches restantes em database.py.

Foco: paths não cobertos por outros testes — seed_demo, delete_pedido,
listagens com filtro, usuarios pendentes, manutenções, busca global, etc.
"""
import pytest
import database as db


def _seed_funcionario(conn, nome="F branch", status="Ativo"):
    cur = conn.execute(
        "INSERT INTO funcionarios (nome, funcao, status, data_admissao) "
        "VALUES (?,?,?,?)", (nome, "Pintor", status, "2024-01-01")
    )
    conn.commit()
    return cur.lastrowid


def _seed_obra(conn, status="Em Andamento", nome="Obra branch"):
    cur = conn.execute(
        "INSERT INTO obras (nome, cliente, endereco, status, data_inicio, "
        "data_fim, valor, equipe, observacoes) VALUES (?,?,?,?,?,?,?,?,?)",
        (nome, "C", "E", status, "2026-01-01", "", 1000.0, "", "")
    )
    conn.commit()
    return cur.lastrowid


def _seed_categoria(conn, nome="CatBranch"):
    db.insert_categoria_ferramenta(conn, nome)
    return nome


def _seed_ferramenta(conn, status="Disponível", tipo=None):
    if tipo is None:
        tipo = _seed_categoria(conn, "TipoBranch")
    db.insert_ferramenta(conn, {"tipo": tipo, "status": status})
    return conn.execute(
        "SELECT id FROM ferramentas WHERE tipo=? ORDER BY id DESC LIMIT 1",
        (tipo,)
    ).fetchone()["id"]


# ── Seed demo ──────────────────────────────────────────────────────
class TestSeedDemo:
    def test_seed_demo_em_db_vazio(self, conn_clean):
        # conn_clean tem schema mas sem dados
        db._seed_demo(conn_clean)
        # Deve ter criado funcionarios
        cnt = conn_clean.execute("SELECT COUNT(*) FROM funcionarios").fetchone()[0]
        assert cnt > 0

    def test_seed_demo_idempotente(self, conn_clean):
        # Semeia uma vez e repete: a 2a chamada deve sair pelo early-return.
        # Antes o teste dependia de um data.db real já populado — em clone novo
        # (data.db é gitignored) a 1a chamada é que semeava, e ele comparava
        # banco vazio com banco recém-semeado.
        db._seed_demo(conn_clean)
        cnt_before = conn_clean.execute("SELECT COUNT(*) FROM funcionarios").fetchone()[0]
        assert cnt_before > 0, "pre-condicao: _seed_demo deve popular no 1o uso"
        db._seed_demo(conn_clean)
        cnt_after = conn_clean.execute("SELECT COUNT(*) FROM funcionarios").fetchone()[0]
        assert cnt_after == cnt_before


# ── Filtros + listagens ────────────────────────────────────────────
class TestFiltros:
    def test_get_funcionarios_com_filtro_nome(self, conn):
        _seed_funcionario(conn, "FiltroAlfa")
        _seed_funcionario(conn, "FiltroBeta")
        result = db.get_funcionarios(conn, filtro="Alfa")
        nomes = [f["nome"] for f in result]
        assert any("Alfa" in n for n in nomes)
        assert not any("Beta" in n for n in nomes)

    def test_get_funcionarios_com_filtro_status(self, conn_clean):
        _seed_funcionario(conn_clean, "Ativo1", "Ativo")
        _seed_funcionario(conn_clean, "Ferias1", "Férias")
        result = db.get_funcionarios(conn_clean, status="Férias")
        assert all(f["status"] == "Férias" for f in result)

    def test_get_obras_com_filtro_status(self, conn_clean):
        _seed_obra(conn_clean, "Em Andamento", "ObraAndamento")
        _seed_obra(conn_clean, "Concluída", "ObraConcluida")
        result = db.get_obras(conn_clean, filtro_status="Concluída")
        assert all(o["status"] == "Concluída" for o in result)

    def test_get_ferramentas_com_filtro_e_status(self, conn_clean):
        cat = _seed_categoria(conn_clean, "FilCat")
        _seed_ferramenta(conn_clean, "Disponível", cat)
        _seed_ferramenta(conn_clean, "Em Uso", cat)
        # filtro+status
        result = db.get_ferramentas(conn_clean, filtro="FilCat", status="Em Uso")
        assert all(f["status"] == "Em Uso" for f in result)

    def test_get_estoque_com_filtro(self, conn_clean):
        conn_clean.execute(
            "INSERT INTO estoque (produto, categoria, unidade, quantidade, "
            "estoque_min, preco_unit) VALUES (?,?,?,?,?,?)",
            ("TintaABC", "Tinta", "L", 10, 2, 30)
        )
        conn_clean.commit()
        result = db.get_estoque(conn_clean, filtro="ABC")
        assert len(result) >= 1


# ── Componentes ────────────────────────────────────────────────────
class TestComponentes:
    def test_insert_componente_ferramenta_inexistente(self, conn):
        from exceptions import FerramentaNotFoundError
        with pytest.raises(FerramentaNotFoundError):
            db.insert_componente(conn, 9999999, {"nome": "X"})

    def test_insert_componente_nome_vazio(self, conn):
        from exceptions import CampoObrigatorioError
        fid = _seed_ferramenta(conn)
        with pytest.raises(CampoObrigatorioError):
            db.insert_componente(conn, fid, {"nome": ""})

    def test_update_componente(self, conn):
        fid = _seed_ferramenta(conn)
        db.insert_componente(conn, fid, {"nome": "C1", "status": "OK"})
        cid = conn.execute(
            "SELECT id FROM componentes WHERE ferramenta_id=? ORDER BY id DESC LIMIT 1",
            (fid,)
        ).fetchone()["id"]
        db.update_componente(conn, cid, {"nome": "C2", "status": "Desgastado"})
        row = conn.execute("SELECT * FROM componentes WHERE id=?", (cid,)).fetchone()
        assert row["nome"] == "C2"
        assert row["status"] == "Desgastado"

    def test_get_componente_inexistente(self, conn):
        result = db.get_componente(conn, 9999999)
        assert result == {}


# ── Manutenções ────────────────────────────────────────────────────
class TestManutencoes:
    def test_insert_manutencao_atualiza_status_ferramenta(self, conn):
        fid = _seed_ferramenta(conn, "Disponível")
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Preventiva",
            "data_entrada": "2026-01-01"
        })
        status = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()["status"]
        assert status == "Manutenção"

    def test_concluir_manutencao_libera_ferramenta(self, conn):
        fid = _seed_ferramenta(conn)
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Corretiva",
            "data_entrada": "2026-01-01"
        })
        mid = conn.execute(
            "SELECT id FROM manutencoes WHERE ferramenta_id=? ORDER BY id DESC LIMIT 1",
            (fid,)
        ).fetchone()["id"]
        result = db.concluir_manutencao(conn, mid)
        assert result is True
        # Ferramenta deve voltar para Disponível
        status = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()["status"]
        assert status == "Disponível"

    def test_concluir_manutencao_inexistente(self, conn):
        result = db.concluir_manutencao(conn, 9999999)
        assert result is False

    def test_concluir_manutencao_ferramenta_em_uso(self, conn):
        """Se ferramenta foi para 'Em Uso' enquanto em manutenção,
        concluir manutenção NÃO libera para Disponível (preserva Em Uso)."""
        fid = _seed_ferramenta(conn)
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Corretiva",
            "data_entrada": "2026-01-01"
        })
        mid = conn.execute(
            "SELECT id FROM manutencoes WHERE ferramenta_id=? ORDER BY id DESC LIMIT 1",
            (fid,)
        ).fetchone()["id"]
        # Força ferramenta para Em Uso por fora
        conn.execute("UPDATE ferramentas SET status='Em Uso' WHERE id=?", (fid,))
        conn.commit()
        db.concluir_manutencao(conn, mid)
        status = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()["status"]
        assert status == "Em Uso"

    def test_insert_manutencao_bloqueia_ferramenta_em_uso(self, conn):
        # Ferramenta em campo não pode ir p/ manutenção (evita estado órfão)
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "Dep",
                                      "destino": "Obra", "data": "2026-01-01",
                                      "responsavel_id": str(funcs)})
        with pytest.raises(db.ValidationError):
            db.insert_manutencao(conn, {"ferramenta_id": fid, "tipo": "Preventiva",
                                        "data_entrada": "2026-01-01"})
        status = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()["status"]
        assert status == "Em Uso"  # inalterado

    def test_get_manutencoes_por_ferramenta(self, conn):
        fid = _seed_ferramenta(conn)
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Preventiva",
            "data_entrada": "2026-01-01"
        })
        result = db.get_manutencoes(conn, ferramenta_id=fid)
        assert len(result) >= 1

    def test_get_ferramenta_historico(self, conn):
        fid = _seed_ferramenta(conn)
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Preventiva",
            "data_entrada": "2026-01-01"
        })
        hist = db.get_ferramenta_historico(conn, fid)
        assert isinstance(hist, list)


# ── Movimentações ──────────────────────────────────────────────────
class TestMovimentacoes:
    def test_concluir_movimentacao_libera_ferramenta(self, conn):
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        mov_id = db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "Depósito",
            "destino": "Obra X", "responsavel_id": str(funcs),
            "data": "2026-01-01",
        })
        # Status deve estar Em Uso
        status = conn.execute(
            "SELECT status FROM ferramentas WHERE id=?", (fid,)
        ).fetchone()["status"]
        assert status == "Em Uso"
        # Conclui
        db.concluir_movimentacao(conn, mov_id)
        status_final = conn.execute(
            "SELECT status FROM ferramentas WHERE id=?", (fid,)
        ).fetchone()["status"]
        assert status_final == "Disponível"

    def test_concluir_movimentacao_inexistente(self, conn):
        # Não levanta — apenas no-op silencioso
        db.concluir_movimentacao(conn, 9999999)

    def test_get_movimentacoes_com_status(self, conn):
        fid = _seed_ferramenta(conn)
        db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "Dep",
            "destino": "Obra", "data": "2026-01-01",
        })
        ativas = db.get_movimentacoes(conn, status="Ativa")
        assert all(m["status"] == "Ativa" for m in ativas)

    def test_get_lotes_respeita_limite(self, conn):
        # limit corta o nº de linhas lidas (perf: não carrega tabela inteira)
        for i in range(5):
            fid = _seed_ferramenta(conn)
            db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "D",
                                          "destino": f"Obra {i}", "data": "2026-01-01"})
        lotes = db.get_lotes(conn, limit=2)
        assert len(lotes) <= 2

    def test_insert_movimentacao_bloqueia_indisponivel(self, conn):
        # Ferramenta já Em Uso não pode ser retirada de novo (sem 2ª saída ativa)
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "Dep",
                                      "destino": "Obra", "data": "2026-01-01",
                                      "responsavel_id": str(funcs)})
        with pytest.raises(db.ValidationError):
            db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "Dep",
                                          "destino": "Obra2", "data": "2026-01-02",
                                          "responsavel_id": str(funcs)})
        n = conn.execute(
            "SELECT COUNT(*) FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa'", (fid,)
        ).fetchone()[0]
        assert n == 1  # só uma saída ativa

    def test_aplicar_conclusao_preserva_manutencao(self, conn):
        # Devolução não sobrescreve 'Manutenção' (preserva status real)
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        mov_id = db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "Dep",
                                               "destino": "Obra", "data": "2026-01-01",
                                               "responsavel_id": str(funcs)})
        # Cenário legado: ferramenta em manutenção com movimentação ainda ativa
        conn.execute("UPDATE ferramentas SET status='Manutenção' WHERE id=?", (fid,))
        conn.commit()
        db.concluir_movimentacao(conn, mov_id)
        status = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()["status"]
        mov = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (mov_id,)).fetchone()["status"]
        assert status == "Manutenção"   # preservado
        assert mov == "Concluída"        # movimentação encerrada


# ── Documentos de retirada ─────────────────────────────────────────
class TestDocumentos:
    def test_create_documento_retirada_mov_inexistente(self, conn):
        result = db.create_documento_retirada(conn, 9999999, "admin")
        assert result is None

    def test_create_documento_retirada_duplicado_retorna_mesmo(self, conn):
        fid = _seed_ferramenta(conn)
        mov_id = db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "D",
            "destino": "O", "data": "2026-01-01",
        })
        num1 = db.create_documento_retirada(conn, mov_id, "admin")
        num2 = db.create_documento_retirada(conn, mov_id, "admin")
        # Mesmo doc — não cria novo
        assert num1 == num2


# ── Kits ───────────────────────────────────────────────────────────
class TestKits:
    def test_get_kit_inexistente(self, conn):
        result = db.get_kit(conn, 9999999)
        assert result == {}

    def test_insert_kit_e_itens(self, conn):
        db.insert_kit(conn, {"codigo": "K1", "nome": "Kit Test", "descricao": "d"},
                     [{"tipo": "Estoque", "item_id": 1, "item_nome": "X", "quantidade": 2}])
        row = conn.execute("SELECT * FROM kits WHERE nome='Kit Test'").fetchone()
        assert row is not None
        itens = conn.execute("SELECT * FROM kit_itens WHERE kit_id=?", (row["id"],)).fetchall()
        assert len(itens) == 1

    def test_get_kits_traz_itens_sem_n1(self, conn):
        # Após refatorar p/ 1 query, cada kit ainda traz seus próprios itens
        db.insert_kit(conn, {"nome": "Kit A"}, [{"tipo": "Estoque", "item_id": 1, "item_nome": "X", "quantidade": 1}])
        db.insert_kit(conn, {"nome": "Kit B"}, [{"tipo": "Estoque", "item_id": 2, "item_nome": "Y", "quantidade": 2},
                                                {"tipo": "Estoque", "item_id": 3, "item_nome": "Z", "quantidade": 3}])
        kits = {k["nome"]: k for k in db.get_kits(conn)}
        assert len(kits["Kit A"]["itens"]) == 1
        assert len(kits["Kit B"]["itens"]) == 2

    def test_json_corrompido_nao_derruba_kit(self, conn):
        # itens_json corrompido no banco → parse defensivo devolve lista vazia
        db.insert_kit(conn, {"nome": "Kit JSON Ruim"}, [])
        kid = conn.execute("SELECT id FROM kits WHERE nome='Kit JSON Ruim'").fetchone()["id"]
        conn.execute(
            "INSERT INTO kit_retiradas (kit_id, kit_nome, responsavel_nome, data_saida,"
            " status, itens_json, faltou_estoque_json, devolucao_json)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (kid, "Kit JSON Ruim", "Resp", "2026-06-01", "Em Campo",
             "{corrompido", "tambem[ruim", "nem-json")
        )
        rid = conn.execute("SELECT MAX(id) FROM kit_retiradas").fetchone()[0]
        conn.commit()
        r = db.get_kit_retirada(conn, rid)
        assert r["itens"] == []
        assert r["faltou"] == []
        assert r["devolucao"] == []
        # listagem também não explode
        todos = db.get_kit_retiradas(conn)
        assert any(x["id"] == rid for x in todos)

    def test_get_relatorio_kit_inexistente(self, conn):
        result = db.get_relatorio_kit(conn, 9999999)
        assert result == {}


# ── Pedidos: branches restantes ────────────────────────────────────
class TestPedidos:
    def test_get_pedido_inexistente(self, conn):
        result = db.get_pedido(conn, 9999999)
        assert result is None

    def test_get_pedidos_status_todos(self, conn):
        result = db.get_pedidos(conn, "Todos")
        assert isinstance(result, list)

    def test_pedido_iniciar_separacao(self, conn):
        # Cobre a transição de status via a função de produção (Pendente→Em Separação).
        pid = db.criar_pedido(conn, "S", None, "", "",
                              [{"nome": "X", "quantidade": 1}], "admin")
        db.pedido_iniciar_separacao(conn, pid)
        row = conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()
        assert row["status"] == "Em Separação"

    def test_cancelar_pedido(self, conn):
        pid = db.criar_pedido(conn, "S", None, "", "",
                              [{"nome": "X", "quantidade": 1}], "admin")
        db.cancelar_pedido(conn, pid)
        row = conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()
        assert row["status"] == "Cancelado"

    def test_delete_pedido_cascade(self, conn):
        pid = db.criar_pedido(conn, "S", None, "", "",
                              [{"nome": "X", "quantidade": 1}], "admin")
        db.delete_pedido(conn, pid)
        # Itens também devem ter sumido
        cnt_itens = conn.execute(
            "SELECT COUNT(*) FROM pedido_itens WHERE pedido_id=?", (pid,)
        ).fetchone()[0]
        assert cnt_itens == 0


# ── Search ─────────────────────────────────────────────────────────
class TestBuscaGlobal:
    def test_search_encontra_em_ferramentas(self, conn):
        cat = _seed_categoria(conn, "SearchTipo")
        _seed_ferramenta(conn, tipo=cat)
        results = db.search_paged(conn, "SearchTipo")["results"]
        types = [r["type"] for r in results]
        assert "ferramenta" in types

    def test_search_encontra_em_estoque(self, conn):
        conn.execute(
            "INSERT INTO estoque (produto, categoria, unidade) VALUES (?,?,?)",
            ("ProdutoSearch", "Tinta", "L")
        )
        conn.commit()
        results = db.search_paged(conn, "ProdutoSearch")["results"]
        assert any(r["type"] == "estoque" for r in results)

    def test_search_encontra_em_obras(self, conn):
        _seed_obra(conn, nome="ObraSearch")
        results = db.search_paged(conn, "ObraSearch")["results"]
        assert any(r["type"] == "obra" for r in results)

    def test_search_encontra_em_funcionarios(self, conn):
        _seed_funcionario(conn, "FuncSearch")
        results = db.search_paged(conn, "FuncSearch")["results"]
        assert any(r["type"] == "funcionario" for r in results)

    def test_search_sem_resultados(self, conn):
        results = db.search_paged(conn, "STRING_INEXISTENTE_XYZ_999")["results"]
        assert results == []


# ── Ferramenta cascade delete ──────────────────────────────────────
class TestFerramentaCascade:
    def test_count_ferramenta_refs(self, conn):
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        # Cria 1 componente + 1 movimentação (concluída) + 1 manutenção.
        # Conclui a movimentação antes da manutenção pois ferramenta Em Uso
        # não pode ir p/ manutenção (guarda de integridade).
        db.insert_componente(conn, fid, {"nome": "Comp1"})
        mov_id = db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "D", "destino": "O",
            "responsavel_id": str(funcs), "data": "2026-01-01"
        })
        db.concluir_movimentacao(conn, mov_id)  # ferramenta volta a Disponível
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "P", "data_entrada": "2026-01-01"
        })
        refs = db.count_ferramenta_refs(conn, fid)
        assert refs["componentes"]   >= 1
        assert refs["manutencoes"]   >= 1
        assert refs["movimentacoes"] >= 1

    def test_delete_ferramenta_inexistente(self, conn):
        with pytest.raises(ValueError):
            db.delete_ferramenta(conn, 9999999)

    def test_delete_ferramenta_cascade(self, conn):
        fid = _seed_ferramenta(conn)
        funcs = _seed_funcionario(conn)
        db.insert_componente(conn, fid, {"nome": "C1"})
        db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "D", "destino": "O",
            "responsavel_id": str(funcs), "data": "2026-01-01"
        })
        summary = db.delete_ferramenta(conn, fid)
        assert "label" in summary
        # Ferramenta sumiu
        row = conn.execute("SELECT * FROM ferramentas WHERE id=?", (fid,)).fetchone()
        assert row is None


# ── Delete estoque/kit/obra ────────────────────────────────────────
class TestDeleteSimples:
    def test_delete_estoque_com_movimentos(self, conn):
        cur = conn.execute(
            "INSERT INTO estoque (produto, categoria, unidade, quantidade) "
            "VALUES (?,?,?,?)", ("DelEst", "T", "L", 10)
        )
        conn.commit()
        eid = cur.lastrowid
        db.registrar_entrada_estoque(conn, eid, 5, "Compra", "NF1", "admin")
        db.delete_estoque(conn, eid)
        # Item removido...
        assert conn.execute("SELECT 1 FROM estoque WHERE id=?", (eid,)).fetchone() is None
        # ...mas os movimentos são PRESERVADOS (registro histórico: ficha EPI NR-6 + custo de obra).
        cnt = conn.execute(
            "SELECT COUNT(*) FROM estoque_movimentos WHERE estoque_id=?", (eid,)
        ).fetchone()[0]
        assert cnt == 1

    def test_delete_kit_com_itens(self, conn):
        db.insert_kit(conn, {"nome": "DelKit"},
                     [{"tipo": "Estoque", "item_id": 1, "item_nome": "X", "quantidade": 1}])
        kid = conn.execute("SELECT id FROM kits WHERE nome='DelKit'").fetchone()["id"]
        db.delete_kit(conn, kid)
        cnt = conn.execute("SELECT COUNT(*) FROM kit_itens WHERE kit_id=?", (kid,)).fetchone()[0]
        assert cnt == 0


class TestLixeira:
    def test_delete_obra_arquiva_e_restaura(self, conn):
        oid = _seed_obra(conn, nome="Obra Lixo")
        db.delete_obra(conn, oid, quem="admin")
        # foi para a lixeira
        lix = db.get_lixeira(conn, tipo="obra")
        assert any(l["rotulo"] == "Obra Lixo" for l in lix)
        assert conn.execute("SELECT COUNT(*) FROM obras WHERE id=?", (oid,)).fetchone()[0] == 0
        # restaura → volta com novo id, lixeira esvazia
        lid = lix[0]["id"]
        tipo, novo_id = db.restaurar_lixeira(conn, lid)
        assert tipo == "obra" and novo_id
        row = conn.execute("SELECT nome FROM obras WHERE id=?", (novo_id,)).fetchone()
        assert row["nome"] == "Obra Lixo"
        assert conn.execute("SELECT COUNT(*) FROM lixeira WHERE id=?", (lid,)).fetchone()[0] == 0

    def test_delete_kit_arquiva_com_itens_e_restaura(self, conn):
        db.insert_kit(conn, {"nome": "Kit Lixo"},
                     [{"tipo": "Estoque", "item_id": 1, "item_nome": "Tinta", "quantidade": 2}])
        kid = conn.execute("SELECT id FROM kits WHERE nome='Kit Lixo'").fetchone()["id"]
        db.delete_kit(conn, kid, quem="admin")
        lix = db.get_lixeira(conn, tipo="kit")
        lid = next(l["id"] for l in lix if l["rotulo"] == "Kit Lixo")
        tipo, novo_id = db.restaurar_lixeira(conn, lid)
        # kit volta com seus itens
        itens = conn.execute("SELECT * FROM kit_itens WHERE kit_id=?", (novo_id,)).fetchall()
        assert len(itens) == 1 and itens[0]["item_nome"] == "Tinta"

    def test_descartar_lixeira(self, conn):
        oid = _seed_obra(conn, nome="Obra Descartar")
        db.delete_obra(conn, oid, quem="admin")
        lid = db.get_lixeira(conn, tipo="obra")[0]["id"]
        db.descartar_lixeira(conn, lid)
        assert conn.execute("SELECT COUNT(*) FROM lixeira WHERE id=?", (lid,)).fetchone()[0] == 0
        # não restaurou a obra
        assert conn.execute("SELECT COUNT(*) FROM obras WHERE nome='Obra Descartar'").fetchone()[0] == 0


# ── Correções de segurança/integridade (revisão 2026-06-28) ──────────
class TestSegFixes2026:
    def _ferr_com_mov(self, conn):
        fid = _seed_ferramenta(conn)
        func = _seed_funcionario(conn)
        db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "D", "destino": "O",
            "responsavel_id": str(func), "data": "2026-01-01"})
        return fid

    def test_delete_ferramenta_arquiva_historico(self, conn):
        # FIX: histórico de movimentações deve ir p/ a lixeira (auditoria preservada)
        import json
        fid = self._ferr_com_mov(conn)
        db.delete_ferramenta(conn, fid, quem="admin")
        snap = json.loads(db.get_lixeira(conn, tipo="ferramenta")[0]["snapshot_json"])
        assert snap["filhos"].get("movimentacoes"), "movimentações devem ser arquivadas"

    def test_restaurar_ferramenta_nao_duplica_historico(self, conn):
        # FIX: restore re-insere só ferramenta (+componentes), não recria movs órfãs
        fid = self._ferr_com_mov(conn)
        db.delete_ferramenta(conn, fid, quem="admin")
        antes = conn.execute("SELECT COUNT(*) FROM movimentacoes").fetchone()[0]
        lid = db.get_lixeira(conn, tipo="ferramenta")[0]["id"]
        db.restaurar_lixeira(conn, lid)
        depois = conn.execute("SELECT COUNT(*) FROM movimentacoes").fetchone()[0]
        assert depois == antes

    def test_pedido_iniciar_separacao_atomico(self, conn):
        pid = db.criar_pedido(conn, "Solic", None, "", "",
                              [{"nome": "X", "quantidade": 1, "unidade": "UN", "tipo": "outro"}], "u")
        assert db.pedido_iniciar_separacao(conn, pid) is True
        assert conn.execute("SELECT status FROM pedidos WHERE id=?", (pid,)).fetchone()[0] == "Em Separação"
        assert db.pedido_iniciar_separacao(conn, pid) is False  # já não está Pendente

    def test_safe_ident(self, conn):
        assert db._safe_ident("categorias_ferramenta") == "categorias_ferramenta"
        for mau in ("x; DROP TABLE usuarios--", "a b", "", "1tab", "t;"):
            with pytest.raises(ValueError):
                db._safe_ident(mau)

    def test_delete_obra(self, conn):
        oid = _seed_obra(conn, nome="DelObra")
        db.delete_obra(conn, oid)
        row = conn.execute("SELECT * FROM obras WHERE id=?", (oid,)).fetchone()
        assert row is None


# ── Usuários ───────────────────────────────────────────────────────
class TestUsuarios:
    def test_get_usuario_by_username_inexistente(self, conn):
        result = db.get_usuario_by_username(conn, "userxyz_99999")
        assert result == {}

    def test_update_usuario_sem_senha(self, conn):
        h, s = db._hash_pwd("OldPwd@2026Test")
        conn.execute(
            "INSERT INTO usuarios (username, nome, senha_hash, salt, role) "
            "VALUES (?,?,?,?,?)",
            ("upduser", "Updates", h, s, "user")
        )
        conn.commit()
        uid = conn.execute("SELECT id FROM usuarios WHERE username='upduser'").fetchone()["id"]
        old_hash = conn.execute("SELECT senha_hash FROM usuarios WHERE id=?", (uid,)).fetchone()["senha_hash"]
        # Update sem senha
        db.update_usuario(conn, uid, {"nome": "Updated", "role": "user", "ativo": "1"})
        new_hash = conn.execute("SELECT senha_hash FROM usuarios WHERE id=?", (uid,)).fetchone()["senha_hash"]
        # Hash não mudou
        assert old_hash == new_hash

    def test_update_usuario_com_senha(self, conn):
        h, s = db._hash_pwd("OrigPwd@2026Test")
        conn.execute(
            "INSERT INTO usuarios (username, nome, senha_hash, salt, role) "
            "VALUES (?,?,?,?,?)",
            ("chguser", "Changing", h, s, "user")
        )
        conn.commit()
        uid = conn.execute("SELECT id FROM usuarios WHERE username='chguser'").fetchone()["id"]
        old_hash = conn.execute("SELECT senha_hash FROM usuarios WHERE id=?", (uid,)).fetchone()["senha_hash"]
        db.update_usuario(conn, uid, {
            "nome": "Changed", "role": "user", "ativo": "1",
            "senha": "NewPwd@2026Forte"
        })
        new_hash = conn.execute("SELECT senha_hash FROM usuarios WHERE id=?", (uid,)).fetchone()["senha_hash"]
        assert old_hash != new_hash

    def test_delete_usuario_admin_bloqueado(self, conn):
        h, s = db._hash_pwd("AdmPwd@2026Test")
        conn.execute(
            "INSERT INTO usuarios (username, nome, senha_hash, salt, role) "
            "VALUES (?,?,?,?,?)",
            ("admin2", "Admin 2", h, s, "admin")
        )
        conn.commit()
        uid = conn.execute("SELECT id FROM usuarios WHERE username='admin2'").fetchone()["id"]
        db.delete_usuario(conn, uid)
        # Admin não é deletado pela query (WHERE role!='admin')
        row = conn.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
        assert row is not None

    def test_update_last_login(self, conn):
        uid = conn.execute("SELECT id FROM usuarios WHERE username='admin'").fetchone()["id"]
        db.update_last_login(conn, uid)
        row = conn.execute("SELECT last_login FROM usuarios WHERE id=?", (uid,)).fetchone()
        assert row["last_login"]

    def test_log_access_e_get(self, conn):
        db.log_access(conn, 1, "admin", "TEST_ACTION", "127.0.0.1")
        logs = db.get_access_log(conn, limit=10)
        assert any(l["acao"] == "TEST_ACTION" for l in logs)


# ── Usuários pendentes ─────────────────────────────────────────────
class TestUsuariosPendentes:
    def test_insert_pendente_username_em_uso(self, conn):
        ok, msg = db.insert_usuario_pendente(conn, "Admin Dup", "admin", "Senha@2026")
        assert ok is False
        assert "uso" in msg.lower() or "aprov" in msg.lower()

    def test_insert_pendente_duplicado(self, conn):
        db.insert_usuario_pendente(conn, "Dup1", "duptest", "Senha@2026Forte")
        ok, msg = db.insert_usuario_pendente(conn, "Dup2", "duptest", "Senha@2026Forte")
        assert ok is False

    def test_aprovar_pendente_sucesso(self, conn):
        db.insert_usuario_pendente(conn, "Pend Ok", "pendok", "PendOk@2026Forte")
        pid = conn.execute(
            "SELECT id FROM usuarios_pendentes WHERE username='pendok'"
        ).fetchone()["id"]
        result = db.aprovar_usuario_pendente(conn, pid)
        assert result is True
        # User foi criado em usuarios
        row = conn.execute("SELECT id FROM usuarios WHERE username='pendok'").fetchone()
        assert row is not None

    def test_aprovar_pendente_inexistente(self, conn):
        result = db.aprovar_usuario_pendente(conn, 9999999)
        assert result is False

    def test_aprovar_pendente_username_ja_tomado(self, conn):
        # Cria pendente
        db.insert_usuario_pendente(conn, "Conflito", "conflito", "ConfPwd@2026")
        pid = conn.execute(
            "SELECT id FROM usuarios_pendentes WHERE username='conflito'"
        ).fetchone()["id"]
        # Cria usuário aprovado com mesmo username por fora
        h, s = db._hash_pwd("ConfPwd@2026")
        conn.execute(
            "INSERT INTO usuarios (username, nome, senha_hash, salt) VALUES (?,?,?,?)",
            ("conflito", "Já existe", h, s)
        )
        conn.commit()
        # Aprovar → deve falhar e remover pendente
        result = db.aprovar_usuario_pendente(conn, pid)
        assert result is False

    def test_rejeitar_pendente(self, conn):
        db.insert_usuario_pendente(conn, "Rej", "rejeitado", "RejPwd@2026")
        pid = conn.execute(
            "SELECT id FROM usuarios_pendentes WHERE username='rejeitado'"
        ).fetchone()["id"]
        db.rejeitar_usuario_pendente(conn, pid)
        row = conn.execute(
            "SELECT * FROM usuarios_pendentes WHERE id=?", (pid,)
        ).fetchone()
        assert row is None


# ── Dashboard stats ────────────────────────────────────────────────
class TestDashboardStats:
    def test_get_dashboard_stats_estrutura(self, conn):
        stats = db.get_dashboard_stats(conn)
        keys = ["total_ferramentas", "ferramentas_disponiveis",
                "ferramentas_em_uso", "ferramentas_manut",
                "estoque_critico", "obras_andamento",
                "movimentacoes_ativas", "funcionarios_ativos"]
        for k in keys:
            assert k in stats

    def test_get_movimentacoes_por_mes(self, conn):
        result = db.get_movimentacoes_por_mes(conn, 2026)
        assert isinstance(result, list)
        assert len(result) == 12
