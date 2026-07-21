"""Busca global (índice FTS5 unificado).

Cobre o que a busca antiga errava: acento, label não-pesquisável, corte
silencioso, curinga do usuário e o LIMIT gasto antes do filtro de permissão.
Também trava a sincronia dos triggers, que é o ponto onde o índice pode
silenciosamente divergir das tabelas de origem.
"""
import pytest

import database as db


def _labels(res):
    return [r["label"] for r in res]


def _buscar(conn, q, **kw):
    """Resultados da busca. A API publica devolve {results, total}; os testes
    que so olham os itens passam por aqui para nao repetir o ["results"]."""
    return db.search_paged(conn, q, **kw)["results"]


@pytest.fixture
def conn_busca(conn_clean):
    """Base pequena e determinística para asserções de ranking."""
    conn_clean.execute(
        "INSERT INTO ferramentas (tipo, numero_tipo, status, local, responsavel_nome)"
        " VALUES ('Furadeira', 1, 'Disponível', 'Depósito', 'João Silva')")
    conn_clean.execute(
        "INSERT INTO ferramentas (tipo, numero_tipo, status, local, responsavel_nome)"
        " VALUES ('Lixadeira', 3, 'Em Uso', 'Obra Galpão', 'Ana Ferreira')")
    conn_clean.execute(
        "INSERT INTO funcionarios (nome, funcao, status)"
        " VALUES ('João Conceição', 'Encarregado', 'Ativo')")
    conn_clean.execute(
        "INSERT INTO estoque (produto, categoria, unidade)"
        " VALUES ('Tinta Acrílica Branca', 'Tintas', 'LT')")
    conn_clean.execute(
        "INSERT INTO obras (nome, cliente, status, endereco)"
        " VALUES ('Galpão Industrial', 'Karton', 'Em Andamento', 'Rua das Indústrias')")
    conn_clean.commit()
    return conn_clean


# ── Acentuação ─────────────────────────────────────────────────────
class TestAcento:
    """O LIKE do SQLite só dobra caixa em ASCII: 'joao' nunca achava 'João'."""

    @pytest.mark.parametrize("termo", ["joao", "JOAO", "João", "joão", "JoAo"])
    def test_acha_joao_escrito_de_qualquer_jeito(self, conn_busca, termo):
        assert "João Conceição" in _labels(_buscar(conn_busca, termo))

    def test_acha_por_palavra_acentuada_no_meio(self, conn_busca):
        assert "João Conceição" in _labels(_buscar(conn_busca, "conceicao"))

    def test_acha_obra_com_til(self, conn_busca):
        assert "Galpão Industrial" in _labels(_buscar(conn_busca, "galpao"))

    def test_acha_estoque_com_acento_agudo(self, conn_busca):
        assert "Tinta Acrílica Branca" in _labels(_buscar(conn_busca, "acrilica"))


# ── Label pesquisável ──────────────────────────────────────────────
class TestLabel:
    """A tela exibia 'Furadeira 1' mas a query só olhava a coluna `tipo`, então
    digitar exatamente o que estava na tela não achava nada."""

    def test_label_completo_com_numero(self, conn_busca):
        assert _labels(_buscar(conn_busca, "Furadeira 1")) == ["Furadeira 1"]

    def test_numero_nao_casa_com_ferramenta_de_outro_numero(self, conn_busca):
        assert "Lixadeira 3" not in _labels(_buscar(conn_busca, "Furadeira 1"))

    def test_filtro_do_modulo_tambem_acha_pelo_numero(self, conn_busca):
        rows = db.get_ferramentas(conn_busca, filtro="Furadeira 1")
        assert [r["label"] for r in rows] == ["Furadeira 1"]

    def test_numero_exato_nao_casa_numero_maior(self, conn_clean):
        # "Furadeira 1" NÃO deve trazer "Furadeira 12" (token numérico é exato,
        # não prefixo — senão '1'* casaria '12', '10'...).
        conn_clean.execute("INSERT INTO ferramentas (tipo,numero_tipo,status) VALUES ('Furadeira',1,'Disponível')")
        conn_clean.execute("INSERT INTO ferramentas (tipo,numero_tipo,status) VALUES ('Furadeira',12,'Disponível')")
        conn_clean.commit()
        labels = _labels(_buscar(conn_clean, "Furadeira 1"))
        assert "Furadeira 1" in labels
        assert "Furadeira 12" not in labels

    def test_texto_continua_prefixo(self, conn_busca):
        # A precisão numérica não pode quebrar o prefixo de texto.
        assert "Furadeira 1" in _labels(_buscar(conn_busca, "furad"))


# ── Ranking ────────────────────────────────────────────────────────
class TestRanking:
    def test_casar_no_label_vence_casar_no_corpo(self, conn_busca):
        # 'João' é label do funcionário e corpo (responsavel_nome) da furadeira.
        res = _buscar(conn_busca, "joao")
        assert len(res) >= 2
        assert res[0]["label"] == "João Conceição"

    def test_prefixo_acha_palavra_inteira(self, conn_busca):
        assert "Furadeira 1" in _labels(_buscar(conn_busca, "furad"))

    def test_sufixo_cai_no_fallback_like(self, conn_busca):
        # FTS5 casa por prefixo; 'radeira' só acha via fallback por substring.
        assert "Furadeira 1" in _labels(_buscar(conn_busca, "radeira"))

    def test_fallback_nao_esconde_tipos(self, conn_clean):
        # No fallback (sufixo), muitas ferramentas não podem esconder o estoque
        # que também casa — merge round-robin dá representação a cada tipo.
        for i in range(25):
            conn_clean.execute("INSERT INTO ferramentas (tipo,numero_tipo,status,local)"
                               " VALUES ('Lixadeira',?,'Disponível','zonaXY')", (i + 1,))
        conn_clean.execute("INSERT INTO estoque (produto,categoria,unidade)"
                           " VALUES ('Item zonaXY','Cat','UN')")
        conn_clean.commit()
        # 'onaXY' é infixo → cai no fallback LIKE
        tipos = {r["type"] for r in _buscar(conn_clean, "onaXY", limit=20)}
        assert "estoque" in tipos and "ferramenta" in tipos

    def test_total_bate_com_a_lista_no_fallback(self, conn_busca):
        # Se results e total decidissem FTS/LIKE separado, o sufixo viria com
        # item na lista e total=0 (o FTS não casa sufixo, o LIKE casa).
        paged = db.search_paged(conn_busca, "radeira")
        assert paged["results"], "sufixo deve achar via fallback"
        assert paged["total"] == len(paged["results"])

    def test_total_do_fts_bate_com_a_lista(self, conn_busca):
        # Caminho FTS (prefixo): total e lista têm de contar a mesma coisa.
        paged = db.search_paged(conn_busca, "joao")
        assert paged["results"]
        assert paged["total"] == len(paged["results"])


# ── Entrada hostil / curingas ──────────────────────────────────────
class TestEntrada:
    def test_porcento_nao_casa_com_tudo(self, conn_busca):
        # Antes ia direto para LIKE '%%%' e devolvia a base inteira.
        assert _buscar(conn_busca, "%%") == []

    def test_underscore_nao_e_curinga(self, conn_busca):
        assert _buscar(conn_busca, "___") == []

    @pytest.mark.parametrize("termo", ['a"b', "a'b", "x AND y", "NEAR(", "*", "^x", "()"])
    def test_sintaxe_do_fts5_nao_explode(self, conn_busca, termo):
        # Operador do FTS5 digitado pelo usuário é texto, não sintaxe.
        _buscar(conn_busca, termo)      # não pode levantar
        db.search_paged(conn_busca, termo)["total"]

    def test_termo_curto_nao_busca(self, conn_busca):
        assert _buscar(conn_busca, "a") == []
        assert db.search_paged(conn_busca, "a")["total"] == 0

    def test_termo_vazio_ou_nulo(self, conn_busca):
        assert _buscar(conn_busca, "") == []
        assert _buscar(conn_busca, None) == []


# ── Sincronia dos triggers ─────────────────────────────────────────
class TestTriggers:
    """Índice é mantido por trigger de DDL — vale inclusive para escrita crua,
    que é o caminho que uma sincronia em Python perderia."""

    def test_insert_cru_entra_no_indice(self, conn_busca):
        conn_busca.execute(
            "INSERT INTO funcionarios (nome, funcao, status)"
            " VALUES ('Zoraide Testemunha', 'Pintor', 'Ativo')")
        conn_busca.commit()
        assert "Zoraide Testemunha" in _labels(_buscar(conn_busca, "zoraide"))

    def test_update_reindexa_e_some_o_valor_antigo(self, conn_busca):
        fid = conn_busca.execute(
            "INSERT INTO funcionarios (nome, funcao, status)"
            " VALUES ('Nome Antigo', 'Pintor', 'Ativo')").lastrowid
        conn_busca.commit()
        conn_busca.execute("UPDATE funcionarios SET nome=? WHERE id=?",
                           ("Nome Novo", fid))
        conn_busca.commit()
        assert _buscar(conn_busca, "antigo") == []
        assert "Nome Novo" in _labels(_buscar(conn_busca, "Nome Novo"))

    def test_delete_remove_do_indice(self, conn_busca):
        fid = conn_busca.execute(
            "INSERT INTO funcionarios (nome, funcao, status)"
            " VALUES ('Some Daqui', 'Pintor', 'Ativo')").lastrowid
        conn_busca.commit()
        conn_busca.execute("DELETE FROM funcionarios WHERE id=?", (fid,))
        conn_busca.commit()
        assert _buscar(conn_busca, "Some Daqui") == []

    def test_indice_nao_deixa_orfao(self, conn_busca):
        fid = conn_busca.execute(
            "INSERT INTO funcionarios (nome, funcao, status)"
            " VALUES ('Efemero', 'Pintor', 'Ativo')").lastrowid
        conn_busca.commit()
        antes = conn_busca.execute("SELECT COUNT(*) FROM busca_idx").fetchone()[0]
        conn_busca.execute("DELETE FROM funcionarios WHERE id=?", (fid,))
        conn_busca.commit()
        depois = conn_busca.execute("SELECT COUNT(*) FROM busca_idx").fetchone()[0]
        assert depois == antes - 1

    def test_reindexar_reconstroi_do_zero(self, conn_busca):
        # Esperado derivado das tabelas de origem — não de um número fixo, que
        # dependeria do estado do data.db de quem roda a suite.
        esperado = sum(
            conn_busca.execute(f"SELECT COUNT(*) FROM {spec['tabela']}").fetchone()[0]
            for spec in db._BUSCA_FONTES.values())
        conn_busca.execute("DELETE FROM busca_idx")
        conn_busca.commit()
        assert conn_busca.execute("SELECT COUNT(*) FROM busca_idx").fetchone()[0] == 0
        assert db.reindexar_busca(conn_busca) == esperado
        assert "João Conceição" in _labels(_buscar(conn_busca, "joao"))

    def test_indice_vazio_ainda_acha_pelo_fallback(self, conn_busca):
        # Índice zerado degrada para o LIKE em vez de devolver nada. Resiliente,
        # mas silencioso: se o índice sumir, a busca fica lenta e sem ranking
        # sem ninguém perceber — por isso reindexar_busca() existe.
        conn_busca.execute("DELETE FROM busca_idx")
        conn_busca.commit()
        assert "João Conceição" in _labels(_buscar(conn_busca, "joao"))


# ── Permissão / escopo ─────────────────────────────────────────────
class TestTipos:
    def test_restringe_por_tipo(self, conn_busca):
        res = _buscar(conn_busca, "joao", tipos=["funcionario"])
        assert [r["type"] for r in res] == ["funcionario"]

    def test_tipo_nao_permitido_nao_vaza(self, conn_busca):
        assert _buscar(conn_busca, "joao", tipos=["obra"]) == []

    def test_lista_de_tipos_vazia_nao_devolve_nada(self, conn_busca):
        assert _buscar(conn_busca, "joao", tipos=[]) == []

    def test_tipo_desconhecido_e_ignorado(self, conn_busca):
        assert _buscar(conn_busca, "joao", tipos=["inexistente"]) == []

    def test_todo_tipo_declara_permissao(self):
        # Fail-closed: entidade nova sem perm no _BUSCA_FONTES não passa daqui.
        assert set(db.BUSCA_PERM_POR_TIPO) == set(db._BUSCA_FONTES)
        assert all(p for p in db.BUSCA_PERM_POR_TIPO.values())


# ── Total / truncamento ────────────────────────────────────────────
class TestTotal:
    """O corte era silencioso: a barra mostrava 20 e nada dizia que havia mais."""

    @pytest.fixture
    def conn_muitos(self, conn_clean):
        for i in range(120):
            conn_clean.execute(
                "INSERT INTO funcionarios (nome, funcao, status)"
                " VALUES (?, 'Pintor', 'Ativo')", (f"Zoraide Teste {i:03d}",))
        conn_clean.commit()
        return conn_clean

    def test_total_conta_alem_do_limite(self, conn_muitos):
        # tipos fixo em funcionario: total independe do resto do banco.
        paged = db.search_paged(conn_muitos, "zoraide", limit=20,
                                tipos=["funcionario"])
        assert len(paged["results"]) == 20
        assert paged["total"] == 120

    def test_limite_e_respeitado(self, conn_muitos):
        assert len(_buscar(conn_muitos, "zoraide", limit=5,
                                 tipos=["funcionario"])) == 5

    def test_limite_tem_teto(self, conn_muitos):
        # limit absurdo do cliente não vira scan sem freio (teto de 100).
        res = _buscar(conn_muitos, "zoraide", limit=10**9,
                            tipos=["funcionario"])
        assert len(res) == 100


# ── Diário ─────────────────────────────────────────────────────────
class TestDiario:
    @pytest.fixture
    def conn_diario(self, conn_clean):
        oid = conn_clean.execute(
            "INSERT INTO obras (nome, cliente, status)"
            " VALUES ('Obra Alfa', 'Karton', 'Em Andamento')").lastrowid
        conn_clean.execute(
            "INSERT INTO diarios (numero, obra_id, data, resumo, equipe_nome,"
            " responsavel, status) VALUES ('DIA-2026-0001', ?, '2026-07-15',"
            " 'Pintura da fachada norte', 'Equipe Bravo', 'Carlos', 'Enviado')",
            (oid,))
        conn_clean.commit()
        return conn_clean

    def test_acha_pelo_numero(self, conn_diario):
        assert "DIA-2026-0001" in _labels(_buscar(conn_diario, "DIA-2026-0001"))

    def test_acha_por_pedaco_do_numero(self, conn_diario):
        assert "DIA-2026-0001" in _labels(_buscar(conn_diario, "0001"))

    def test_acha_pelo_resumo(self, conn_diario):
        assert "DIA-2026-0001" in _labels(_buscar(conn_diario, "fachada"))

    def test_acha_pela_equipe(self, conn_diario):
        assert "DIA-2026-0001" in _labels(_buscar(conn_diario, "bravo"))

    def test_url_aponta_para_o_detalhe(self, conn_diario):
        res = _buscar(conn_diario, "fachada")
        assert res[0]["url"].startswith("/diarios/")

    def test_nome_da_obra_nao_arrasta_o_diario(self, conn_diario):
        # Decisão de desenho: buscar a obra devolve a OBRA, não seus diários —
        # senão uma obra com 40 diários afoga o resultado certo.
        tipos = [r["type"] for r in _buscar(conn_diario, "Alfa")]
        assert "obra" in tipos
        assert "diario" not in tipos


# ── Filtros das listagens ──────────────────────────────────────────
class TestFiltroModulo:
    def test_funcionario_por_funcao(self, conn_busca):
        # Antes o filtro só olhava `nome`, divergindo da busca global.
        rows = db.get_funcionarios(conn_busca, filtro="encarregado")
        assert [r["nome"] for r in rows] == ["João Conceição"]

    def test_funcionario_sem_acento(self, conn_busca):
        rows = db.get_funcionarios(conn_busca, filtro="joao")
        assert [r["nome"] for r in rows] == ["João Conceição"]

    def test_estoque_sem_acento(self, conn_busca):
        rows = db.get_estoque(conn_busca, filtro="acrilica")
        assert [r["produto"] for r in rows] == ["Tinta Acrílica Branca"]

    def test_ferramenta_por_local_sem_acento(self, conn_busca):
        rows = db.get_ferramentas(conn_busca, filtro="deposito")
        assert [r["label"] for r in rows] == ["Furadeira 1"]

    def test_curinga_no_filtro_nao_lista_tudo(self, conn_busca):
        assert db.get_funcionarios(conn_busca, filtro="%") == []
        assert db.get_estoque(conn_busca, filtro="%") == []
        assert db.get_ferramentas(conn_busca, filtro="%") == []


# ── "Você quis dizer?" (correção de digitação local) ───────────────
class TestCorrecao:
    def test_corrige_erro_de_digitacao(self, conn_busca):
        # 'furadera' (falta i) não acha nada; corrige p/ 'furadeira' e acha.
        paged = db.search_paged(conn_busca, "furadera")
        assert paged["correcao"] is not None
        assert paged["correcao"]["para"] == "furadeira"
        assert paged["results"], "após corrigir, deve haver resultado"
        assert "Furadeira 1" in _labels(paged["results"])

    def test_corrige_so_a_palavra_errada(self, conn_busca):
        # multi-palavra: 'galpao industral' -> corrige só 'industral'.
        paged = db.search_paged(conn_busca, "galpao industral")
        assert paged["correcao"] is not None
        assert "industrial" in paged["correcao"]["para"]
        assert "Galpão Industrial" in _labels(paged["results"])

    def test_termo_certo_nao_gera_correcao(self, conn_busca):
        assert db.search_paged(conn_busca, "furadeira")["correcao"] is None

    def test_com_resultados_nao_tenta_corrigir(self, conn_busca):
        # Se já acha, não mexe (correcao só age no zero-resultado).
        assert db.search_paged(conn_busca, "joao")["correcao"] is None

    def test_lixo_nao_corrige_nem_quebra(self, conn_busca):
        paged = db.search_paged(conn_busca, "xzqwkph")
        assert paged["correcao"] is None
        assert paged["results"] == []

    def test_nao_corrige_palavra_longa_em_curta_demais(self, conn_busca):
        # 'lixadeirazzz' não deve virar uma palavra curta comum qualquer.
        paged = db.search_paged(conn_busca, "lixadeirazzz")
        if paged["correcao"]:
            assert len(paged["correcao"]["para"]) >= len("lixadeirazzz") - 2

    def test_correcao_respeita_o_escopo_de_tipos(self, conn_busca):
        # 'furadeira' só existe em ferramenta; se a busca é restrita a obra,
        # não deve sugerir 'furadeira' (não vaza vocabulário de outro domínio).
        paged = db.search_paged(conn_busca, "furadera", tipos=["obra"])
        assert paged["correcao"] is None

    def test_envelope_sempre_tem_a_chave_correcao(self, conn_busca):
        assert "correcao" in db.search_paged(conn_busca, "joao")
        assert "correcao" in db.search_paged(conn_busca, "a")   # termo curto


# ── Endpoint /api/search ───────────────────────────────────────────
class TestApiSearch:
    @pytest.fixture
    def semear(self):
        """Insere no MESMO banco temporário para onde o client aponta.
        Sem isso os testes de API passariam num banco vazio mesmo com a busca
        quebrada — asserção vazia não é cobertura."""
        def _semear():
            conn = db.get_conn()      # DB_PATH já patchado pela fixture client
            conn.execute(
                "INSERT INTO funcionarios (nome, funcao, status)"
                " VALUES ('Zoraide Testemunha', 'Encarregado', 'Ativo')")
            conn.execute(
                "INSERT INTO estoque (produto, categoria, unidade)"
                " VALUES ('Tinta Zoraide Especial', 'Tintas', 'LT')")
            conn.commit()
            conn.close()
        return _semear

    def test_envelope_tem_results_query_e_total(self, client, semear):
        semear()
        r = client.get("/api/search?q=zoraide")
        assert r.status_code == 200
        body = r.get_json()
        assert set(body) == {"results", "query", "total", "correcao"}
        assert body["query"] == "zoraide"
        assert body["total"] == 2
        assert {x["type"] for x in body["results"]} == {"funcionario", "estoque"}

    def test_resultado_traz_os_campos_que_o_js_consome(self, client, semear):
        semear()
        item = client.get("/api/search?q=zoraide").get_json()["results"][0]
        assert set(item) == {"type", "icon", "label", "sub", "url"}

    def test_limit_da_query_string_e_respeitado(self, client, semear):
        semear()
        body = client.get("/api/search?q=zoraide&limit=1").get_json()
        assert len(body["results"]) == 1
        assert body["total"] == 2     # total ignora o limite

    def test_termo_curto_devolve_vazio(self, client):
        body = client.get("/api/search?q=a").get_json()
        assert body["results"] == []
        assert body["total"] == 0

    def test_exige_login(self, client_anon):
        r = client_anon.get("/api/search?q=joao")
        assert r.status_code in (302, 401)

    def test_usuario_comum_so_ve_o_que_tem_permissao(self, client_user):
        tc, _csrf, _fid = client_user
        conn = db.get_conn()
        conn.execute(
            "INSERT INTO estoque (produto, categoria, unidade)"
            " VALUES ('Tinta Comum Teste', 'Tintas', 'LT')")
        conn.commit()
        conn.close()
        # client_user tem estoque+movimentacoes+visualizacao, NÃO tem funcionarios.
        body = tc.get("/api/search?q=comum").get_json()
        tipos = {r["type"] for r in body["results"]}
        assert "estoque" in tipos, "deveria ver o que tem permissão"
        assert "funcionario" not in tipos, "não deveria ver funcionário"
        # 'Usuario Comum' (funcionário criado pela fixture) existe e casa 'comum'
        assert body["total"] >= 1

    def test_curinga_via_http_nao_despeja_a_base(self, client, semear):
        semear()
        assert client.get("/api/search?q=%25%25").get_json()["results"] == []
        # prova que a base NÃO está vazia — senão o assert acima seria vácuo
        assert client.get("/api/search?q=zoraide").get_json()["results"]
