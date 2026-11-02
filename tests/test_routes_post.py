"""Cobertura de rotas POST: CRUD, workflows, transições de estado."""
from tests.forms import post_form, form_data
import os
import pytest


def test_api_erro_padronizado(client):
    # Erro de API deve vir como {"error": ...} + 404
    r = client.get("/api/ferramenta/99999999/local")
    assert r.status_code == 404
    assert "error" in r.get_json()


def test_api_ferramentas_respeita_limit(client):
    import database as db
    conn = db.get_conn()
    cat = conn.execute("SELECT nome FROM categorias_ferramenta LIMIT 1").fetchone()
    cat = cat["nome"] if cat else None
    if cat:
        for _ in range(3):
            db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
    conn.close()
    r = client.get("/api/ferramentas?limit=2")
    assert r.status_code == 200
    assert len(r.get_json()) <= 2


def test_notificacoes_nao_alertam_ferramenta_com_funcionario_ha_muito_tempo(client):
    import database as db
    fid, label = _seed_ferramenta_db()
    funcionario_id = _seed_funcionario_db("Funcionário Notificação")
    conn = db.get_conn()
    db.insert_movimentacao(conn, {
        "ferramenta_id": str(fid),
        "origem": "Depósito",
        "destino": "Obra Antiga",
        "responsavel_id": str(funcionario_id),
        "data": "2020-01-01",
    })
    conn.close()

    payload = client.get("/api/notificacoes").get_json()
    mensagens = [n["msg"] for n in payload["notificacoes"]]
    # O antigo alerta usava o nome da pessoa ("Ferramenta X com João há...")
    # e não continha a palavra "funcionário". O identificador exclusivo da
    # ferramenta torna a trava independente do texto exato da mensagem.
    assert not any(label in msg for msg in mensagens)


def test_acessibilidade_estrutura_basica():
    """Guarda anti-regressão de acessibilidade (WCAG): skip-link, main, foco
    visível, labels associados no macro e aria em ícones-chave."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rd = lambda *p: open(os.path.join(here, *p), encoding="utf-8").read()
    base = rd("templates", "base.html")
    assert 'class="skip-link"' in base and 'href="#main"' in base
    assert 'id="main"' in base
    assert 'aria-label="Notificações"' in base and 'role="dialog"' in base
    css = rd("static", "css", "base.css")
    assert ":focus-visible" in css and ".skip-link" in css
    ui = rd("templates", "macros", "_ui.html")
    assert 'for="f_{{ name }}"' in ui and 'id="f_{{ name }}"' in ui


def test_base_js_escapa_dados_dinamicos_innerHTML():
    """Guarda anti-regressão: base.js injeta dados do banco (notificações,
    busca) via innerHTML — devem passar por esc() ou seria stored XSS.

    label/sub da busca vão por _highlight(), que destaca o trecho casado; por
    isso o guard cobre também o corpo do _highlight — é lá que o dado do banco
    encosta no innerHTML agora.
    """
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "static", "js", "base.js"), encoding="utf-8") as f:
        js = f.read()
    assert "function esc(" in js
    for trecho in ["esc(notif.msg)", "esc(item.icon)", "esc(item.url)", "esc(q)"]:
        assert trecho in js, f"base.js sem escape em {trecho} (risco XSS)"
    # label/sub passam pelo _highlight em vez do esc() direto.
    for trecho in ["_highlight(item.label", "_highlight(item.sub"]:
        assert trecho in js, f"base.js sem _highlight em {trecho}"
    # Todo retorno do _highlight tem de ser escapado: a única marcação literal
    # permitida ali é o <mark> que nós mesmos montamos.
    corpo = js.split("function _highlight(")[1].split("\nfunction ")[0]
    assert "return esc(s)" in corpo, "_highlight devolve texto cru sem faixa casada"
    assert corpo.count("esc(s.slice(") == 3, "_highlight monta trecho sem esc()"
    assert "+ s +" not in corpo and "+ texto +" not in corpo
    # Não pode haver concatenação crua dos campos de usuário em innerHTML
    for cru in ["+ notif.msg +", "+ item.label +", "+ item.sub +"]:
        assert cru not in js, f"base.js com dado cru em innerHTML: {cru}"


# ── Helpers de seed ────────────────────────────────────────────────
def _seed_ferramenta_db(produto_status="Disponível"):
    """Cria ferramenta direto no DB (via db.insert_ferramenta).
    Retorna (id, label)."""
    import database as db
    conn = db.get_conn()
    cat_existente = conn.execute(
        "SELECT nome FROM categorias_ferramenta LIMIT 1"
    ).fetchone()
    cat = cat_existente["nome"] if cat_existente else "Lixadeira Elétrica"
    if not cat_existente:
        db.insert_categoria_ferramenta(conn, cat)
    db.insert_ferramenta(conn, {"tipo": cat, "status": produto_status})
    row = conn.execute(
        "SELECT id, tipo, numero_tipo FROM ferramentas WHERE tipo=? ORDER BY id DESC LIMIT 1",
        (cat,)
    ).fetchone()
    fid = row["id"]
    label = f"{row['tipo']} {row['numero_tipo']}"
    conn.close()
    return fid, label


def _seed_funcionario_db(nome="Func POST Test"):
    import database as db
    conn = db.get_conn()
    cur = conn.execute(
        "INSERT INTO funcionarios (nome, funcao, telefone, email, status, "
        "data_admissao, observacoes) VALUES (?,?,?,?,?,?,?)",
        (nome, "Pintor", "1234", "", "Ativo", "2024-01-01", "")
    )
    conn.commit()
    fid = cur.lastrowid
    conn.close()
    return fid


def _seed_estoque_db(produto="EstoquePOST", qtd=10):
    import database as db
    conn = db.get_conn()
    cur = conn.execute(
        "INSERT INTO estoque (produto, categoria, unidade, quantidade, "
        "estoque_min, preco_unit, fornecedor, observacoes) VALUES (?,?,?,?,?,?,?,?)",
        (produto, "Tinta", "L", qtd, 2.0, 30.0, "X", "")
    )
    conn.commit()
    eid = cur.lastrowid
    conn.close()
    return eid


def _seed_obra_db(nome="ObraPOST"):
    import database as db
    conn = db.get_conn()
    cur = conn.execute(
        "INSERT INTO obras (nome, cliente, endereco, status, data_inicio, "
        "data_fim, valor, equipe, observacoes) VALUES (?,?,?,?,?,?,?,?,?)",
        (nome, "C", "E", "Em Andamento", "2026-01-01", "", 1000.0, "", "")
    )
    conn.commit()
    oid = cur.lastrowid
    conn.close()
    return oid


def _seed_kit_db(nome="KitPOST"):
    import database as db
    conn = db.get_conn()
    cur = conn.execute(
        "INSERT INTO kits (codigo, nome, status, descricao) VALUES (?,?,?,?)",
        ("K001", nome, "Disponível", "kit teste")
    )
    conn.commit()
    kid = cur.lastrowid
    conn.close()
    return kid


def _seed_pedido_db():
    import database as db
    conn = db.get_conn()
    pid = db.criar_pedido(
        conn, "Solicitante POST", None, "Obra X", "obs",
        [{"nome": "Item 1", "quantidade": 2, "unidade": "UN", "tipo": "outro"}],
        "admin"
    )
    item_id = conn.execute(
        "SELECT id FROM pedido_itens WHERE pedido_id=? ORDER BY id LIMIT 1", (pid,)
    ).fetchone()["id"]
    conn.close()
    return pid, item_id


# ── CRUD Ferramenta ────────────────────────────────────────────────
class TestFerramentaCRUD:
    def test_post_nova_ferramenta_sucesso(self, client, csrf_token):
        import database as db
        conn = db.get_conn()
        cat = conn.execute("SELECT nome FROM categorias_ferramenta LIMIT 1").fetchone()["nome"]
        conn.close()
        response = post_form(client, "/ferramentas/nova", data={
            "csrf_token": csrf_token, "tipo": cat, "status": "Disponível",
            "local": "Depósito", "marca": "BoschPOST", "observacoes": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        ferr = conn.execute(
            "SELECT * FROM ferramentas WHERE tipo=? AND marca='BoschPOST' ORDER BY id DESC LIMIT 1", (cat,)
        ).fetchone()
        conn.close()
        assert ferr is not None
        assert ferr["local"] == "Depósito"

    def test_post_nova_ferramenta_tipo_invalido(self, client, csrf_token):
        # Tipo não cadastrado → flash error mas 200 (re-renderiza)
        response = post_form(client, "/ferramentas/nova", data={
            "csrf_token": csrf_token, "tipo": "TIPO_INEXISTENTE_XYZ_999",
            "status": "Disponível",
        })
        assert response.status_code == 200

    def test_ferramenta_label_com_aspas_nao_quebra_pagina(self, client, csrf_token):
        # Nome com aspas simples ia parar dentro de onclick="...'...'" → XSS/JS quebrado.
        # Com |tojson o atributo escapa corretamente e a página renderiza.
        import database as db
        conn = db.get_conn()
        db.insert_categoria_ferramenta(conn, "Serra O'Brien \"XSS\"")
        db.insert_ferramenta(conn, {"tipo": "Serra O'Brien \"XSS\"", "status": "Disponível"})
        conn.close()
        response = client.get("/ferramentas")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Serra O" in html
        # A lista atual renderiza o nome como texto e usa links por ID.
        # Aspas permanecem no texto exibido, sem virar código de evento.
        from html.parser import HTMLParser
        class Nomes(HTMLParser):
            def __init__(self):
                super().__init__(); self.textos = []; self.eventos = []
            def handle_data(self, data):
                self.textos.append(data)
            def handle_starttag(self, tag, attrs):
                self.eventos.extend(v for k, v in attrs if k.startswith('on'))
        pagina = Nomes(); pagina.feed(html)
        assert any('Serra O\'Brien "XSS"' in texto for texto in pagina.textos)
        assert not any('Serra O' in (evento or '') for evento in pagina.eventos)

    def test_post_editar_ferramenta_recusa_estado_sem_retirada(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        funcs = _seed_funcionario_db("Resp Test")
        response = post_form(client, f"/ferramentas/editar/{fid}", data={
            "csrf_token": csrf_token, "status": "Em Uso",
            "local": "Obra X", "responsavel_id": str(funcs), "marca": "",
        })
        assert response.status_code == 200
        conn = db.get_conn()
        ferr = conn.execute("SELECT status, local FROM ferramentas WHERE id=?", (fid,)).fetchone()
        conn.close()
        assert ferr["status"] == "Disponível"
        assert ferr["local"] == "Depósito"

    def test_post_editar_ferramenta_inexistente(self, client, csrf_token):
        response = client.get("/ferramentas/editar/9999999")
        assert response.status_code == 302  # _not_found redireciona

    def test_post_excluir_ferramenta_admin(self, client, csrf_token):
        fid, _ = _seed_ferramenta_db()
        response = client.post(f"/ferramentas/excluir/{fid}", data={
            "csrf_token": csrf_token,
        })
        assert response.status_code == 302

    def test_post_excluir_ferramenta_inexistente(self, client, csrf_token):
        response = client.post("/ferramentas/excluir/9999999", data={
            "csrf_token": csrf_token,
        })
        assert response.status_code == 302


# ── Componentes ────────────────────────────────────────────────────
class TestComponentes:
    def test_post_novo_componente(self, client, csrf_token):
        fid, _ = _seed_ferramenta_db()
        response = post_form(client, f"/ferramentas/{fid}/componentes/novo", data={
            "csrf_token": csrf_token, "nome": "Polca Lateral",
            "status": "OK", "quantidade": "2", "observacoes": "",
        })
        assert response.status_code == 302

    def test_get_componente_editar(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        cur = conn.execute(
            "INSERT INTO componentes (ferramenta_id, nome, status, quantidade) "
            "VALUES (?,?,?,?)", (fid, "Disco", "OK", 1)
        )
        conn.commit()
        cid = cur.lastrowid
        conn.close()
        r = client.get(f"/componentes/editar/{cid}")
        assert r.status_code == 200
        r = post_form(client, f"/componentes/editar/{cid}", data={
            "csrf_token": csrf_token, "nome": "Disco Novo",
            "status": "Desgastado", "quantidade": "1", "observacoes": "trocar",
        })
        assert r.status_code == 302

    def test_componente_editar_inexistente(self, client):
        response = client.get("/componentes/editar/9999999")
        assert response.status_code == 302

    def test_componente_novo_ferramenta_inexistente(self, client):
        response = client.get("/ferramentas/9999999/componentes/novo")
        assert response.status_code == 302


# ── Manutenções ────────────────────────────────────────────────────
class TestManutencoes:
    def test_post_nova_manutencao(self, client, csrf_token):
        fid, _ = _seed_ferramenta_db()
        response = client.post(f"/ferramentas/{fid}/manutencao/nova", data={
            "csrf_token": csrf_token, "tipo": "Preventiva",
            "descricao": "Revisão motor", "custo": "150",
            "data_entrada": "2026-05-01", "data_retorno_prev": "2026-05-10",
            "responsavel": "Oficina X", "observacoes": "",
        })
        assert response.status_code == 302

    def test_post_concluir_manutencao(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        db.insert_manutencao(conn, {
            "ferramenta_id": fid, "tipo": "Preventiva",
            "descricao": "t", "data_entrada": "2026-01-01",
        })
        mid = conn.execute(
            "SELECT id FROM manutencoes WHERE ferramenta_id=? ORDER BY id DESC LIMIT 1",
            (fid,)
        ).fetchone()["id"]
        conn.close()
        response = client.post(f"/manutencoes/{mid}/concluir", data={
            **form_data(client, f"/manutencoes/{mid}/concluir"),
            "resultado": "Reparada",
            "csrf_token": csrf_token,
            "descricao": "Revisão e troca de rolamento",
            "responsavel": "Oficina X",
            "custo": "275.40",
            "observacoes": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        man = conn.execute(
            "SELECT status, descricao, responsavel, custo, data_retorno_real "
            "FROM manutencoes WHERE id=?", (mid,)
        ).fetchone()
        conn.close()
        assert man["status"] == "Concluida"
        assert man["descricao"] == "Revisão e troca de rolamento"
        assert man["responsavel"] == "Oficina X"
        assert man["custo"] == 275.40
        assert man["data_retorno_real"]

    def test_manutencao_ferramenta_inexistente(self, client):
        response = client.get("/ferramentas/9999999/manutencao/nova")
        assert response.status_code == 302

    def test_notificacao_manutencao_acima_de_15_dias(self, client, csrf_token):
        import database as db
        fid, label = _seed_ferramenta_db()
        response = client.post(f"/ferramentas/{fid}/manutencao/nova", data={
            "csrf_token": csrf_token,
        })
        assert response.status_code == 302
        conn = db.get_conn()
        conn.execute(
            "UPDATE manutencoes SET data_entrada=date(hoje_br(),'-16 days') "
            "WHERE ferramenta_id=?", (fid,),
        )
        conn.commit()
        conn.close()

        payload = client.get("/api/notificacoes").get_json()
        mensagens = [n["msg"] for n in payload["notificacoes"]]
        assert f"{label} em manutenção há 16 dias" in mensagens


# ── Movimentações ──────────────────────────────────────────────────
class TestMovimentacoes:
    def test_post_nova_movimentacao_simples(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        funcs = _seed_funcionario_db("Mov Func")
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "ferramenta_id": str(fid),
            "origem": "Depósito", "destino": "Obra X",
            "responsavel_id": str(funcs), "data": "2026-05-01",
            "data_retorno": "", "motivo": "Pintura",
        })
        # Redireciona pro documento E grava de fato (302 sozinho não prova nada:
        # CSRF/permissão/erro também redirecionam).
        assert response.status_code == 302
        conn = db.get_conn()
        mov = conn.execute(
            "SELECT * FROM movimentacoes WHERE destino='Obra X' AND ferramenta_id=?", (fid,)
        ).fetchone()
        ferr = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()
        doc = conn.execute(
            "SELECT * FROM documentos_retirada WHERE movimentacao_id=?", (mov["id"],)
        ).fetchone()
        conn.close()
        assert mov is not None
        assert ferr["status"] == "Em Uso"
        assert doc is not None

    def test_post_movimentacao_ferramenta_invalida_nao_cria_nada(self, client, csrf_token):
        # Uma ferramenta válida + uma inexistente no mesmo POST: pré-validação
        # deve rejeitar TUDO (nada de estado parcial commitado).
        import database as db
        fid, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Mov Parcial")
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token,
            "ferramenta_ids": [str(fid), "99999999"],
            "destino": "Obra Parcial", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        })
        assert response.status_code == 200
        assert 'Seleção não encontrada' in response.get_data(as_text=True)
        assert 'value="Obra Parcial" selected' in response.get_data(as_text=True)
        conn = db.get_conn()
        n = conn.execute(
            "SELECT COUNT(*) FROM movimentacoes WHERE destino='Obra Parcial'"
        ).fetchone()[0]
        ferr = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()
        conn.close()
        assert n == 0
        assert ferr["status"] != "Em Uso"  # ferramenta válida não ficou presa

    def test_saida_lote_compartilha_lote_id(self, client, csrf_token):
        # Saída de 2 ferramentas → 2 linhas com o MESMO lote_id (1 movimentação na tela)
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Lote Func")
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-lote-1",
            "ferramenta_ids": [str(fid1), str(fid2)],
            "destino": "Obra Lote", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        rows = conn.execute(
            "SELECT lote_id FROM movimentacoes WHERE destino='Obra Lote'"
        ).fetchall()
        lotes = db.get_lotes(conn, status="Ativa")
        conn.close()
        assert len(rows) == 2
        assert rows[0]["lote_id"] and rows[0]["lote_id"] == rows[1]["lote_id"]
        # get_lotes agrupa: 1 lote com 2 itens
        lote = next(l for l in lotes if l["destino"] == "Obra Lote")
        assert lote["total"] == 2 and lote["em_campo"] == 2

    def test_devolver_lote_parcial_deixa_pendente(self, client, csrf_token):
        # Devolve 1 de 2; a outra fica em campo e o lote segue Ativo
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Lote Parcial")
        post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-lote-2",
            "ferramenta_ids": [str(fid1), str(fid2)],
            "destino": "Obra Parc", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        })
        conn = db.get_conn()
        movs = conn.execute(
            "SELECT id, ferramenta_id, lote_id FROM movimentacoes WHERE destino='Obra Parc' ORDER BY id"
        ).fetchall()
        lote_id = movs[0]["lote_id"]
        volta = movs[0]["id"]
        conn.close()
        r = post_form(client, f"/movimentacoes/devolver/{lote_id}", data={
            "csrf_token": csrf_token, "voltou": [str(volta)],
        })
        assert r.status_code == 302
        conn = db.get_conn()
        m0 = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (movs[0]["id"],)).fetchone()
        m1 = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (movs[1]["id"],)).fetchone()
        f0 = conn.execute("SELECT status FROM ferramentas WHERE id=?", (movs[0]["ferramenta_id"],)).fetchone()
        f1 = conn.execute("SELECT status FROM ferramentas WHERE id=?", (movs[1]["ferramenta_id"],)).fetchone()
        lote = db.get_lote(conn, lote_id)
        conn.close()
        assert m0["status"] == "Concluída" and f0["status"] == "Disponível"
        assert m1["status"] == "Ativa" and f1["status"] == "Em Uso"
        assert lote["status"] == "Ativa" and lote["em_campo"] == 1

    def test_devolver_lote_total_atomico(self, client, csrf_token):
        # Devolver todas as ferramentas do lote numa transação → lote concluído
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Lote Total")
        post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-lote-tot",
            "ferramenta_ids": [str(fid1), str(fid2)],
            "destino": "Obra Total", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        })
        conn = db.get_conn()
        movs = conn.execute(
            "SELECT id, ferramenta_id, lote_id FROM movimentacoes WHERE destino='Obra Total' ORDER BY id"
        ).fetchall()
        lote_id = movs[0]["lote_id"]
        ids = [str(m["id"]) for m in movs]
        conn.close()
        r = post_form(client, f"/movimentacoes/devolver/{lote_id}", data={
            "csrf_token": csrf_token, "voltou": ids,
        })
        assert r.status_code == 302
        conn = db.get_conn()
        statuses = [conn.execute("SELECT status FROM movimentacoes WHERE id=?", (m["id"],)).fetchone()[0] for m in movs]
        ferr = [conn.execute("SELECT status FROM ferramentas WHERE id=?", (m["ferramenta_id"],)).fetchone()[0] for m in movs]
        lote = db.get_lote(conn, lote_id)
        conn.close()
        assert all(s == "Concluída" for s in statuses)
        assert all(s == "Disponível" for s in ferr)
        assert lote["status"] == "Concluída" and lote["em_campo"] == 0

    def test_marcar_nao_devolvida_por_ferramenta(self, client, csrf_token):
        # Marca pendência pela ferramenta (na lista Em Uso) → flag na mov ativa + pendências
        import database as db
        fid, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Pendencia Func")
        post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-pend-1",
            "ferramenta_ids": [str(fid)],
            "destino": "Obra Pend", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        })
        r = post_form(client, f"/ferramentas/{fid}/nao-devolvida", data={
            "csrf_token": csrf_token, "valor": "1", "justificativa": "Não recebida na conferência",
        })
        assert r.status_code == 302
        conn = db.get_conn()
        mov = conn.execute("SELECT nao_devolvida FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa'", (fid,)).fetchone()
        pend = db.get_pendencias_ferramentas(conn)
        conn.close()
        assert mov["nao_devolvida"] == 1
        assert fid in pend
        # ferramenta NÃO em uso → nada altera
        outra, _ = _seed_ferramenta_db()
        r2 = client.post(f"/ferramentas/{outra}/nao-devolvida", data={"csrf_token": csrf_token, "valor": "1"})
        assert r2.status_code == 302
        assert '/ferramentas' in r2.location
        conn = db.get_conn()
        assert outra not in db.get_pendencias_ferramentas(conn)
        conn.close()

    def test_devolver_lote_concluido_nao_reabre(self, client, csrf_token):
        # Lote 100% devolvido → GET /devolver redireciona (não reabre form vazio)
        import database as db
        fid, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Lote Fechado")
        post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-fechado",
            "ferramenta_ids": [str(fid)], "destino": "Obra Fechada",
            "responsavel_id": str(func_id), "data": "2026-06-01",
        })
        conn = db.get_conn()
        mov = conn.execute("SELECT id, lote_id FROM movimentacoes WHERE destino='Obra Fechada'").fetchone()
        conn.close()
        post_form(client, f"/movimentacoes/devolver/{mov['lote_id']}", data={
            "csrf_token": csrf_token, "voltou": [str(mov["id"])],
        })
        # Lote agora concluído: GET deve redirecionar
        r = client.get(f"/movimentacoes/devolver/{mov['lote_id']}")
        assert r.status_code == 302

    def test_devolver_lote_nada_marcado_nao_devolve(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Lote Nada")
        post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "form_token": "tok-nada",
            "ferramenta_ids": [str(fid)], "destino": "Obra Nada",
            "responsavel_id": str(func_id), "data": "2026-06-01",
        })
        conn = db.get_conn()
        mov = conn.execute("SELECT id, ferramenta_id, lote_id FROM movimentacoes WHERE destino='Obra Nada'").fetchone()
        conn.close()
        r = post_form(client, f"/movimentacoes/devolver/{mov['lote_id']}", data={
            "csrf_token": csrf_token,  # voltou ausente
        })
        assert r.status_code == 302
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (mov["id"],)).fetchone()[0]
        fst = conn.execute("SELECT status FROM ferramentas WHERE id=?", (mov["ferramenta_id"],)).fetchone()[0]
        conn.close()
        assert st == "Ativa" and fst == "Em Uso"  # nada devolvido

    def test_viewer_readonly_bloqueado_em_post(self, client_viewer):
        # Usuário só-leitura: GET ferramentas OK, mas POST de mutação bloqueado (sem efeito)
        import database as db
        tc, csrf = client_viewer
        assert tc.get("/ferramentas?status=Em+Uso").status_code == 200
        r = post_form(tc, "/movimentacoes/nova", data={
            "csrf_token": csrf, "ferramenta_ids": ["1"],
            "destino": "X", "responsavel_id": "1", "data": "2026-06-01",
        })
        assert r.status_code == 302  # redirect dashboard (perm negada)
        conn = db.get_conn()
        n = conn.execute("SELECT COUNT(*) FROM movimentacoes WHERE destino='X'").fetchone()[0]
        conn.close()
        assert n == 0  # nada criado

    def test_post_movimentacao_idempotente_mesmo_token(self, client, csrf_token):
        # Reenvio com a mesma identificação assinada não pode duplicar.
        import database as db
        fid, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Mov Idem")
        payload = {
            "csrf_token": csrf_token, "form_token": "tok-idem-abc",
            "ferramenta_ids": [str(fid)],
            "destino": "Obra Idem", "responsavel_id": str(func_id),
            "data": "2026-06-01",
        }
        payload = form_data(client, "/movimentacoes/nova", payload)
        r1 = client.post("/movimentacoes/nova", data=dict(payload))
        r2 = client.post("/movimentacoes/nova", data=dict(payload))
        assert r1.status_code == 302
        assert r2.status_code == 302
        conn = db.get_conn()
        n = conn.execute(
            "SELECT COUNT(*) FROM movimentacoes WHERE destino='Obra Idem'"
        ).fetchone()[0]
        conn.close()
        assert n == 1

    def test_post_concluir_movimentacao(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        mov_id = db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "Depósito",
            "destino": "Obra Y", "data": "2026-05-01",
        })
        conn.close()
        response = client.post(f"/movimentacoes/concluir/{mov_id}", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302
        assert '/movimentacoes/devolver/' in response.location
        response = post_form(client, response.location, data={'voltou':[str(mov_id)]})
        assert response.status_code == 302
        conn = db.get_conn()
        mov = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (mov_id,)).fetchone()
        ferr = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()
        conn.close()
        assert mov["status"] == "Concluída"
        assert ferr["status"] == "Disponível"

    def test_get_documento_retirada_inexistente(self, client):
        response = client.get("/documento/retirada/9999999")
        assert response.status_code == 302

    def test_get_documento_retirada_existente(self, client, csrf_token):
        import database as db
        fid, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        mov_id = db.insert_movimentacao(conn, {
            "ferramenta_id": str(fid), "origem": "Depósito",
            "destino": "Obra Z", "data": "2026-05-01",
        })
        db.create_documento_retirada(conn, mov_id, "admin")
        conn.close()
        response = client.get(f"/documento/retirada/{mov_id}")
        assert response.status_code == 200

    def test_post_movimentacao_multi_ferramentas(self, client, csrf_token):
        import json
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Mov Multi Func")
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token,
            "ferramenta_ids": [str(fid1), str(fid2)],
            "destino": "Obra Multi", "responsavel_id": str(func_id),
            "data": "2026-06-01", "data_retorno": "", "motivo": "Multi",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        movs = conn.execute(
            "SELECT * FROM movimentacoes WHERE destino='Obra Multi' ORDER BY id"
        ).fetchall()
        assert len(movs) == 2
        for fid in (fid1, fid2):
            f = conn.execute("SELECT status FROM ferramentas WHERE id=?", (fid,)).fetchone()
            assert f["status"] == "Em Uso"
        doc = conn.execute(
            "SELECT * FROM documentos_retirada WHERE movimentacao_id=?", (movs[0]["id"],)
        ).fetchone()
        assert doc is not None
        assert len(json.loads(doc["itens_json"])) == 2
        assert json.loads(doc["mov_ids_json"]) == [movs[0]["id"], movs[1]["id"]]
        conn.close()

    def test_documento_lookup_por_qualquer_mov_do_grupo(self, client, csrf_token):
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        m1 = db.insert_movimentacao(conn, {"ferramenta_id": str(fid1), "origem": "Dep",
                                           "destino": "Obra G", "data": "2026-06-01"})
        m2 = db.insert_movimentacao(conn, {"ferramenta_id": str(fid2), "origem": "Dep",
                                           "destino": "Obra G", "data": "2026-06-01"})
        numero = db.create_documento_retirada(conn, [m1, m2], "admin")
        doc_via_m2 = db.get_documento_retirada(conn, m2)
        conn.close()
        assert doc_via_m2.get("numero") == numero
        response = client.get(f"/documento/retirada/{m2}")
        assert response.status_code == 200

    def test_concluir_mov_individual_de_grupo(self, client, csrf_token):
        import database as db
        fid1, _ = _seed_ferramenta_db()
        fid2, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        m1 = db.insert_movimentacao(conn, {"ferramenta_id": str(fid1), "origem": "Oficina",
                                           "destino": "Obra H", "data": "2026-06-01"})
        m2 = db.insert_movimentacao(conn, {"ferramenta_id": str(fid2), "origem": "Veículo",
                                           "destino": "Obra H", "data": "2026-06-01"})
        db.create_documento_retirada(conn, [m1, m2], "admin")
        conn.close()
        response = client.post(f"/movimentacoes/concluir/{m2}", data={"csrf_token": csrf_token})
        assert response.status_code == 302
        assert '/movimentacoes/devolver/' in response.location
        response = post_form(client, response.location, data={'voltou':[str(m2)]})
        assert response.status_code == 302
        conn = db.get_conn()
        f2 = conn.execute("SELECT status, local FROM ferramentas WHERE id=?", (fid2,)).fetchone()
        assert f2["status"] == "Disponível"
        assert f2["local"] == "Veículo"
        mov1 = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (m1,)).fetchone()
        assert mov1["status"] == "Ativa"
        conn.close()

    def test_documento_legado_sem_itens_json(self, client):
        import database as db
        conn = db.get_conn()
        conn.execute(
            "INSERT INTO documentos_retirada (numero,movimentacao_id,ferramenta_label,origem,"
            "destino,responsavel,data,data_retorno_prev,motivo,emitido_por,timestamp) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("RET-1999-0001", 888888, "Martelo Legado 1", "Depósito",
             "Obra Velha", "Resp Legado", "1999-01-01", "", "", "admin", "1999-01-01 10:00")
        )
        conn.execute(
            "INSERT INTO movimentacoes (ferramenta_id,ferramenta_desc,origem,destino,"
            "responsavel_id,responsavel_nome,data,status) VALUES (?,?,?,?,?,?,?,?)",
            (None, "Martelo Legado 1", "Depósito", "Obra Velha", None, "Resp Legado",
             "1999-01-01", "Concluída")
        )
        mov_id = conn.execute("SELECT MAX(id) FROM movimentacoes").fetchone()[0]
        conn.execute("UPDATE documentos_retirada SET movimentacao_id=? WHERE numero='RET-1999-0001'",
                     (mov_id,))
        conn.commit()
        conn.close()
        response = client.get(f"/documento/retirada/{mov_id}")
        assert response.status_code == 200
        assert "Martelo Legado 1" in response.get_data(as_text=True)

    def test_user_comum_multi_forca_proprio_responsavel(self, client_user):
        import database as db
        tc, csrf, proprio_fid = client_user
        fid1, _ = _seed_ferramenta_db()
        outro_func = _seed_funcionario_db("Outro Func Multi")
        response = post_form(tc, "/movimentacoes/nova", data={
            "csrf_token": csrf,
            "ferramenta_ids": [str(fid1)],
            "destino": "Obra Propria", "responsavel_id": str(outro_func),
            "data": "2026-06-01", "data_retorno": "", "motivo": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        mov = conn.execute(
            "SELECT responsavel_id FROM movimentacoes WHERE destino='Obra Propria'"
        ).fetchone()
        conn.close()
        assert mov["responsavel_id"] == proprio_fid

    def test_post_movimentacao_sem_ferramentas(self, client, csrf_token):
        import database as db
        conn = db.get_conn()
        antes = conn.execute("SELECT COUNT(*) FROM movimentacoes").fetchone()[0]
        conn.close()
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token, "destino": "Obra Vazia",
            "responsavel_id": "", "data": "2026-06-01",
        })
        assert response.status_code == 200
        conn = db.get_conn()
        depois = conn.execute("SELECT COUNT(*) FROM movimentacoes").fetchone()[0]
        conn.close()
        assert depois == antes

    def test_post_movimentacao_ignora_vazios_e_duplicatas(self, client, csrf_token):
        import database as db
        fid1, _ = _seed_ferramenta_db()
        func_id = _seed_funcionario_db("Func Dedupe")
        response = post_form(client, "/movimentacoes/nova", data={
            "csrf_token": csrf_token,
            "ferramenta_ids": ["", str(fid1), str(fid1)],
            "destino": "Obra Dedupe", "responsavel_id": str(func_id),
            "data": "2026-06-01", "data_retorno": "", "motivo": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        n = conn.execute(
            "SELECT COUNT(*) FROM movimentacoes WHERE destino='Obra Dedupe'"
        ).fetchone()[0]
        conn.close()
        assert n == 1

    def test_create_documento_aceita_int_legado(self, client):
        import database as db
        fid, _ = _seed_ferramenta_db()
        conn = db.get_conn()
        mov_id = db.insert_movimentacao(conn, {"ferramenta_id": str(fid), "origem": "Dep",
                                               "destino": "Obra Int", "data": "2026-06-01"})
        numero = db.create_documento_retirada(conn, mov_id, "admin")
        doc = db.get_documento_retirada(conn, mov_id)
        conn.close()
        assert numero and numero.startswith("RET-")
        assert doc["numero"] == numero
        assert len(doc["itens"]) == 1


# ── Kits (locação) ─────────────────────────────────────────────────
class TestKits:
    def _seed_estoque_kit(self, client, csrf_token, qtd="10", nome="EstoqueParaKit"):
        post_form(client, "/estoque/novo", data={
            "csrf_token": csrf_token, "produto": nome, "categoria": "Tinta",
            "unidade": "UN", "quantidade": qtd, "estoque_min": "2",
            "preco_unit": "5", "fornecedor": "X", "observacoes": "",
        })
        import database as db
        conn = db.get_conn()
        eid = conn.execute("SELECT id FROM estoque WHERE produto=?", (nome,)).fetchone()[0]
        conn.close()
        return eid

    def _seed_func_kit(self, nome="Resp Kit"):
        import database as db
        conn = db.get_conn()
        cur = conn.execute(
            "INSERT INTO funcionarios (nome, funcao, status, data_admissao) VALUES (?,?,?,?)",
            (nome, "Pintor", "Ativo", "2024-01-01")
        )
        conn.commit(); fid = cur.lastrowid; conn.close()
        return fid

    def _seed_obra_kit(self, nome="Obra Kit"):
        import database as db
        conn = db.get_conn()
        cur = conn.execute("INSERT INTO obras (nome, status) VALUES (?,?)", (nome, "Em Andamento"))
        conn.commit(); oid = cur.lastrowid; conn.close()
        return oid

    def _criar_kit(self, client, csrf_token, nome, eid, qtd="2"):
        post_form(client, "/cadastros/kits/novo", data={
            "csrf_token": csrf_token, "codigo": "K", "nome": nome,
            "descricao": "", f"estoque_{eid}": qtd,
        })
        import database as db
        conn = db.get_conn()
        kid = conn.execute("SELECT id FROM kits WHERE nome=?", (nome,)).fetchone()[0]
        conn.close()
        return kid

    def test_criar_kit_em_cadastros(self, client, csrf_token):
        eid = self._seed_estoque_kit(client, csrf_token, nome="EstCriarKit")
        r = post_form(client, "/cadastros/kits/novo", data={
            "csrf_token": csrf_token, "codigo": "KC", "nome": "Kit Cadastro",
            "descricao": "", f"estoque_{eid}": "2",
        })
        assert r.status_code == 302

    def test_get_kits_home(self, client):
        assert client.get("/kits").status_code == 200

    def test_get_kit_retirar(self, client):
        assert client.get("/kits/retirar").status_code == 200

    def test_get_kit_movimentacoes(self, client):
        assert client.get("/kits/movimentacoes").status_code == 200

    def test_retirar_kit_decrementa_estoque(self, client, csrf_token):
        import database as db
        eid = self._seed_estoque_kit(client, csrf_token, qtd="10", nome="EstRetira")
        kid = self._criar_kit(client, csrf_token, "Kit Retira", eid, qtd="3")
        fid = self._seed_func_kit("Retira Resp")
        oid = self._seed_obra_kit("Obra Retira")
        r = post_form(client, "/kits/retirar", data={
            "csrf_token": csrf_token, "responsavel_id": str(fid), "kit_ids": str(kid),
            "obra_id": str(oid),
        })
        assert r.status_code == 302
        conn = db.get_conn()
        q = float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])
        conn.close()
        assert q == 7.0  # 10 - 3

    def test_retirar_kit_quantidade_multipla(self, client, csrf_token):
        import database as db
        # Kit com 1 item (qtd 1 por unidade), estoque 10. Retira 3 unidades.
        eid = self._seed_estoque_kit(client, csrf_token, qtd="10", nome="EstQtdMult")
        kid = self._criar_kit(client, csrf_token, "Kit QtdMult", eid, qtd="1")
        fid = self._seed_func_kit("Qtd Resp")
        oid = self._seed_obra_kit("Obra QtdMult")
        r = post_form(client, "/kits/retirar", data={
            "csrf_token": csrf_token, "responsavel_id": str(fid),
            "kit_ids": str(kid), f"qtd_{kid}": "3", "obra_id": str(oid),
        })
        assert r.status_code == 302
        conn = db.get_conn()
        q = float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])
        n = conn.execute(
            "SELECT COUNT(*) FROM kit_retiradas WHERE kit_id=?", (kid,)
        ).fetchone()[0]
        conn.close()
        assert q == 7.0  # 10 - (1 item × 3 unidades)
        assert n == 3    # 3 retiradas independentes

    def test_devolver_admin_reentra_estoque(self, client, csrf_token):
        import database as db
        eid = self._seed_estoque_kit(client, csrf_token, qtd="10", nome="EstDevol")
        kid = self._criar_kit(client, csrf_token, "Kit Devol", eid, qtd="4")
        fid = self._seed_func_kit("Devol Resp")
        oid = self._seed_obra_kit("Obra Devol")
        post_form(client, "/kits/retirar", data={
            "csrf_token": csrf_token, "responsavel_id": str(fid), "kit_ids": str(kid),
            "obra_id": str(oid),
        })
        conn = db.get_conn()
        rid = conn.execute("SELECT id FROM kit_retiradas ORDER BY id DESC LIMIT 1").fetchone()[0]
        q_after = float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])
        conn.close()
        post_data = {"csrf_token": csrf_token}
        post_data[f"ok_{eid}"] = "3"
        post_data[f"faltou_{eid}"] = "0"
        post_data[f"quebrou_{eid}"] = "1"
        post_data[f"perdeu_{eid}"] = "0"
        post_data[f"obs_{eid}"] = ""
        r = client.post(f"/kits/devolver/{rid}", data=post_data)
        assert r.status_code == 302
        conn = db.get_conn()
        q = float(conn.execute("SELECT quantidade FROM estoque WHERE id=?", (eid,)).fetchone()[0])
        st = conn.execute("SELECT status FROM kit_retiradas WHERE id=?", (rid,)).fetchone()[0]
        conn.close()
        assert q == q_after + 3.0  # só OK reentra
        assert st == "Devolvido"

    def test_devolver_inexistente(self, client):
        assert client.get("/kits/devolver/999999").status_code == 302

    def test_excluir_kit_admin(self, client, csrf_token):
        import database as db
        eid = self._seed_estoque_kit(client, csrf_token, nome="EstDelKit")
        kid = self._criar_kit(client, csrf_token, "Kit Excluir", eid, qtd="1")
        r = client.post(f"/cadastros/kits/excluir/{kid}", data={"csrf_token": csrf_token})
        assert r.status_code == 302
        conn = db.get_conn()
        row = conn.execute("SELECT 1 FROM kits WHERE id=?", (kid,)).fetchone()
        conn.close()
        assert row is None

    def test_get_relatorio_kit_inexistente(self, client):
        response = client.get("/relatorio/kit/9999999")
        assert response.status_code == 302


# ── Pedidos ────────────────────────────────────────────────────────
class TestPedidos:
    def test_post_novo_pedido(self, client, csrf_token):
        import database as db
        conn = db.get_conn()
        oid = conn.execute("INSERT INTO obras (nome,status) VALUES (?,?)",
                           ("Obra A", "Em Andamento")).lastrowid
        conn.commit()
        conn.close()
        response = post_form(client, "/pedidos/novo", data={
            "csrf_token": csrf_token, "solicitante": "Pedro Novo",
            "obra_id": str(oid), "observacoes": "obs",
            "item_nome[]": ["Item 1"], "item_qtd[]": ["2"],
            "item_unidade[]": ["UN"], "item_tipo[]": ["outro"],
            "item_id[]": [""],
        })
        assert response.status_code == 302

    def test_post_novo_pedido_solicitante_vazio(self, client, csrf_token):
        response = post_form(client, "/pedidos/novo", data={
            "csrf_token": csrf_token, "solicitante": "",
            "item_nome[]": ["X"], "item_qtd[]": ["1"],
            "item_unidade[]": ["UN"], "item_tipo[]": ["outro"],
            "item_id[]": [""],
        })
        # Flash error mas 200
        assert response.status_code == 200

    def test_post_novo_pedido_sem_itens(self, client, csrf_token):
        response = post_form(client, "/pedidos/novo", data={
            "csrf_token": csrf_token, "solicitante": "X",
        })
        assert response.status_code == 200

    def test_get_pedido_detalhe(self, client):
        pid, _ = _seed_pedido_db()
        response = client.get(f"/pedidos/{pid}")
        assert response.status_code == 200

    def test_get_pedido_inexistente(self, client):
        response = client.get("/pedidos/9999999")
        assert response.status_code == 302

    def test_post_pedido_iniciar(self, client, csrf_token):
        pid, _ = _seed_pedido_db()
        response = client.post(f"/pedidos/{pid}/iniciar", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302

    def test_post_pedido_concluir(self, client, csrf_token):
        pid, item_id = _seed_pedido_db()
        response = post_form(client, f"/pedidos/{pid}/concluir", data={
            "csrf_token": csrf_token,
            f"status_{item_id}": "Atendido",
            f"qtd_atendida_{item_id}": "2",
            f"motivo_{item_id}": "",
            f"origem_{item_id}": "Compra direta NF teste",
        })
        assert response.status_code == 302

    def test_get_pedido_concluir(self, client):
        pid, _ = _seed_pedido_db()
        response = client.get(f"/pedidos/{pid}/concluir")
        assert response.status_code == 200

    def test_pedido_concluir_inexistente(self, client):
        response = client.get("/pedidos/9999999/concluir")
        assert response.status_code == 302

    def test_post_pedido_cancelar(self, client, csrf_token):
        pid, _ = _seed_pedido_db()
        response = client.post(f"/pedidos/{pid}/cancelar", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302

    def test_post_pedido_cancelar_concluido(self, client, csrf_token):
        import database as db
        pid, _ = _seed_pedido_db()
        conn = db.get_conn()
        # Força status Concluído via SQL (o helper atualizar_status_pedido era
        # código morto e foi removido).
        conn.execute("UPDATE pedidos SET status='Concluído',"
                     " data_conclusao=date('now','localtime') WHERE id=?", (pid,))
        conn.commit()
        conn.close()
        response = client.post(f"/pedidos/{pid}/cancelar", data={
            "csrf_token": csrf_token
        })
        # Não cancela mas retorna 302 com flash error
        assert response.status_code == 302

    def test_post_pedido_excluir(self, client, csrf_token):
        pid, _ = _seed_pedido_db()
        response = client.post(f"/pedidos/{pid}/excluir", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302

    def test_api_buscar_item_com_q(self, client):
        _seed_estoque_db("BuscaItem")
        response = client.get("/api/pedidos/buscar_item?q=Busca")
        assert response.status_code == 200


# ── Categorias e Marcas ────────────────────────────────────────────
class TestListasSimples:
    def test_post_categoria_add(self, client, csrf_token):
        response = client.post("/ferramentas/categorias", data={
            "csrf_token": csrf_token, "acao": "add", "nome": "CategoriaTeste",
        })
        assert response.status_code == 302

    def test_post_categoria_duplicada(self, client, csrf_token):
        client.post("/ferramentas/categorias", data={
            "csrf_token": csrf_token, "acao": "add", "nome": "CategoriaDup",
        })
        # Segunda vez → flash warning mas 302
        response = client.post("/ferramentas/categorias", data={
            "csrf_token": csrf_token, "acao": "add", "nome": "CategoriaDup",
        })
        assert response.status_code == 302

    def test_post_categoria_del(self, client, csrf_token):
        client.post("/ferramentas/categorias", data={
            "csrf_token": csrf_token, "acao": "add", "nome": "CatDelTest",
        })
        response = client.post("/ferramentas/categorias", data={
            "csrf_token": csrf_token, "acao": "del", "nome": "CatDelTest",
        })
        assert response.status_code == 302

    def test_post_marca_add_del(self, client, csrf_token):
        r1 = client.post("/ferramentas/marcas", data={
            "csrf_token": csrf_token, "acao": "add", "nome": "MarcaTest",
        })
        assert r1.status_code == 302
        r2 = client.post("/ferramentas/marcas", data={
            "csrf_token": csrf_token, "acao": "del", "nome": "MarcaTest",
        })
        assert r2.status_code == 302


# ── Usuários ───────────────────────────────────────────────────────
class TestUsuarios:
    def test_post_novo_usuario_sucesso(self, client, csrf_token):
        response = post_form(client, "/setup/usuarios/novo", data={
            "csrf_token": csrf_token, "username": "newuser1",
            "nome": "New User", "senha": "Senha@Forte2026",
            "role": "user", "ativo": "1",
            "perm_ferramentas": "1", "perm_estoque": "1",
        })
        assert response.status_code == 302

    def test_post_novo_usuario_senha_fraca(self, client, csrf_token):
        response = post_form(client, "/setup/usuarios/novo", data={
            "csrf_token": csrf_token, "username": "weakuser",
            "nome": "Weak", "senha": "123",
        })
        # Re-renderiza com flash error
        assert response.status_code == 200

    def test_post_editar_usuario(self, client, csrf_token):
        # admin sempre id=1
        response = post_form(client, "/setup/usuarios/editar/1", data={
            "csrf_token": csrf_token, "nome": "Administrador Editado",
            "role": "admin", "ativo": "1",
            "perm_ferramentas": "1", "perm_estoque": "1",
        })
        assert response.status_code == 302

    def test_post_editar_usuario_nova_senha(self, client, csrf_token):
        # Cria user
        post_form(client, "/setup/usuarios/novo", data={
            "csrf_token": csrf_token, "username": "tochange",
            "nome": "To Change", "senha": "OldPass@2026",
            "role": "user", "ativo": "1",
        })
        import database as db
        conn = db.get_conn()
        uid = conn.execute("SELECT id FROM usuarios WHERE username='tochange'").fetchone()["id"]
        conn.close()
        response = post_form(client, f"/setup/usuarios/editar/{uid}", data={
            "csrf_token": csrf_token, "nome": "Changed",
            "role": "user", "ativo": "1",
            "senha": "NewPass@2026Forte",
        })
        assert response.status_code == 302

    def test_post_editar_usuario_senha_fraca(self, client, csrf_token):
        response = post_form(client, "/setup/usuarios/editar/1", data={
            "csrf_token": csrf_token, "nome": "Admin",
            "role": "admin", "ativo": "1",
            "senha": "abc",  # fraca
        })
        assert response.status_code == 200

    def test_post_excluir_usuario_admin_bloqueado(self, client, csrf_token):
        # admin id=1 não pode ser excluído
        response = post_form(client, "/setup/usuarios/excluir/1", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302

    def test_post_excluir_usuario_normal(self, client, csrf_token):
        post_form(client, "/setup/usuarios/novo", data={
            "csrf_token": csrf_token, "username": "todelete",
            "nome": "ToDel", "senha": "DelPass@2026Forte",
            "role": "user", "ativo": "1",
        })
        import database as db
        conn = db.get_conn()
        uid = conn.execute("SELECT id FROM usuarios WHERE username='todelete'").fetchone()["id"]
        conn.close()
        response = post_form(client, f"/setup/usuarios/excluir/{uid}", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302


# ── Registro Público ───────────────────────────────────────────────
class TestRegistro:
    def test_post_registro_sucesso(self, client_anon):
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        # Garante session com csrf (rota /registro gera token)
        client_anon.get('/registro')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/registro", data={
            "csrf_token": csrf, "nome": "Reg Novo",
            "username": "regnovo", "senha": "Senha@Reg2026",
            "senha2": "Senha@Reg2026",
        })
        assert response.status_code in (200, 302)

    def test_post_registro_campos_vazios(self, client_anon):
        client_anon.get('/registro')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/registro", data={
            "csrf_token": csrf, "nome": "", "username": "", "senha": "",
        })
        assert response.status_code == 200

    def test_post_registro_senha_fraca(self, client_anon):
        client_anon.get('/registro')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/registro", data={
            "csrf_token": csrf, "nome": "R", "username": "userx",
            "senha": "123", "senha2": "123",
        })
        assert response.status_code == 200

    def test_post_registro_senhas_diferentes(self, client_anon):
        client_anon.get('/registro')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/registro", data={
            "csrf_token": csrf, "nome": "R", "username": "user2",
            "senha": "Senha@Forte2026", "senha2": "Senha@Outra2026",
        })
        assert response.status_code == 200

    def test_logged_user_redirected_from_registro(self, client):
        # Cliente logado tenta acessar /registro → redirecionado
        response = client.get("/registro")
        assert response.status_code == 302

    def test_logged_user_redirected_from_login(self, client):
        response = client.get("/login")
        assert response.status_code == 302


# ── Pendentes (admin approval flow) ────────────────────────────────
class TestPendentes:
    def test_aprovar_pendente_sucesso(self, client, csrf_token, client_anon):
        # Cria via /registro
        client_anon.get('/registro')
        with client_anon.session_transaction() as sess:
            csrf_anon = sess.get('csrf_token', '')
        client_anon.post("/registro", data={
            "csrf_token": csrf_anon, "nome": "Pendente Tst",
            "username": "pendenteok", "senha": "PendOk@2026Forte",
            "senha2": "PendOk@2026Forte",
        })
        import database as db
        conn = db.get_conn()
        prow = conn.execute(
            "SELECT id FROM usuarios_pendentes WHERE username='pendenteok'"
        ).fetchone()
        conn.close()
        if prow:
            response = client.post(f"/setup/pendentes/aprovar/{prow['id']}", data={
                "csrf_token": csrf_token
            })
            assert response.status_code == 302

    def test_aprovar_pendente_inexistente(self, client, csrf_token):
        response = client.post("/setup/pendentes/aprovar/9999999", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302

    def test_rejeitar_pendente(self, client, csrf_token):
        response = client.post("/setup/pendentes/rejeitar/9999999", data={
            "csrf_token": csrf_token
        })
        assert response.status_code == 302


# ── Login (POST) ───────────────────────────────────────────────────
class TestLoginPost:
    def test_login_credenciais_invalidas(self, client_anon):
        client_anon.get('/login')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/login", data={
            "csrf_token": csrf, "username": "noexiste", "password": "wrongpass",
        })
        assert response.status_code == 200

    def test_login_com_next_url_relativa(self, client_anon):
        client_anon.get('/login')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/login", data={
            "csrf_token": csrf, "username": "admin",
            "password": os.environ["ADMIN_PASSWORD"],
            "next": "/ferramentas",
        })
        assert response.status_code == 302

    def test_login_com_next_url_externa_rejeitada(self, client_anon):
        client_anon.get('/login')
        with client_anon.session_transaction() as sess:
            csrf = sess.get('csrf_token', '')
        response = client_anon.post("/login", data={
            "csrf_token": csrf, "username": "admin",
            "password": os.environ["ADMIN_PASSWORD"],
            "next": "http://evil.com/phish",
        })
        # Não segue redirect malicioso, manda pro dashboard
        assert response.status_code == 302
        assert b"evil.com" not in response.data


# ── Estoque CRUD POST ──────────────────────────────────────────────
class TestEstoqueCRUD:
    def test_post_novo_estoque(self, client, csrf_token):
        response = post_form(client, "/estoque/novo", data={
            "csrf_token": csrf_token, "produto": "NovoEstoque",
            "categoria": "Tinta", "unidade": "L", "quantidade": "20",
            "estoque_min": "5", "preco_unit": "50", "fornecedor": "X",
            "observacoes": "",
        })
        assert response.status_code == 302

    def test_post_editar_estoque(self, client, csrf_token):
        import database as db
        eid = _seed_estoque_db("EditarEst")
        response = post_form(client, f"/estoque/editar/{eid}", data={
            "csrf_token": csrf_token, "produto": "EditarEst Atualizado",
            "categoria": "Tinta", "unidade": "L",
            "estoque_min": "3", "preco_unit": "40", "fornecedor": "Y",
            "observacoes": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        item = conn.execute("SELECT produto, quantidade, fornecedor FROM estoque WHERE id=?", (eid,)).fetchone()
        conn.close()
        assert item["produto"] == "EditarEst Atualizado"
        assert float(item["quantidade"]) == 10.0  # cadastro não movimenta saldo
        assert item["fornecedor"] == "Y"

    def test_get_editar_estoque_inexistente(self, client):
        response = client.get("/estoque/editar/9999999")
        assert response.status_code == 302

    def test_get_estoque_historico_inexistente(self, client):
        response = client.get("/estoque/9999999/historico")
        assert response.status_code == 302


# ── Obras CRUD POST ────────────────────────────────────────────────
class TestObrasCRUD:
    def test_post_editar_obra(self, client, csrf_token):
        import database as db
        oid = _seed_obra_db("ObraEditarPOST")
        response = post_form(client, f"/obras/editar/{oid}", data={
            "csrf_token": csrf_token, "nome": "Obra Atualizada",
            "cliente": "C2", "endereco": "E2", "status": "Concluída",
            "data_inicio": "2026-01-01", "data_fim": "2026-05-01",
            "valor": "2000", "equipe": "", "observacoes": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        obra = conn.execute("SELECT nome, status, cliente FROM obras WHERE id=?", (oid,)).fetchone()
        conn.close()
        assert obra["nome"] == "Obra Atualizada"
        assert obra["status"] == "Concluída"
        assert obra["cliente"] == "C2"

    def test_get_editar_obra_inexistente(self, client):
        response = client.get("/obras/editar/9999999")
        assert response.status_code == 302


# ── Funcionarios CRUD POST ─────────────────────────────────────────
class TestFuncionariosCRUD:
    def test_post_editar_funcionario(self, client, csrf_token):
        import database as db
        fid = _seed_funcionario_db("FuncEditar")
        response = post_form(client, f"/funcionarios/editar/{fid}", data={
            "csrf_token": csrf_token, "nome": "Func Atualizado",
            "funcao": "Encarregado", "telefone": "5555", "email": "",
            "status": "Ativo", "data_admissao": "2024-01-01",
            "observacoes": "",
        })
        assert response.status_code == 302
        conn = db.get_conn()
        f = conn.execute("SELECT nome, funcao, telefone FROM funcionarios WHERE id=?", (fid,)).fetchone()
        conn.close()
        assert f["nome"] == "Func Atualizado"
        assert f["funcao"] == "Encarregado"
        assert f["telefone"] == "5555"

    def test_get_editar_funcionario_inexistente(self, client):
        response = client.get("/funcionarios/editar/9999999")
        assert response.status_code == 302
