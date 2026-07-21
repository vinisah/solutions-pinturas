"""routes.admin — cadastros, setup, exportações CSV, force-disconnect."""
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _exportar_handler, _audit


def register(app):

    @app.route("/cadastros")
    @auth.login_required
    @auth.perm_required('cadastros')
    def cadastros():
        conn = _conn()
        total_f    = len(db.get_ferramentas(conn))
        total_e    = len(db.get_estoque(conn))
        total_o    = len(db.get_obras(conn))
        total_func = len(db.get_funcionarios(conn))
        total_k    = len(db.get_kits(conn))
        conn.close()
        return render_template("cadastros.html",
                               total_f=total_f, total_e=total_e,
                               total_o=total_o, total_func=total_func,
                               total_k=total_k)

    # ── Lixeira (recuperação de exclusões) ────────────────────────
    @app.route("/admin/lixeira")
    @auth.admin_required
    def lixeira():
        conn = _conn()
        itens = db.get_lixeira(conn)
        conn.close()
        return render_template("lixeira.html", itens=itens)

    @app.route("/admin/lixeira/<int:id_>/restaurar", methods=["POST"])
    @auth.admin_required
    def lixeira_restaurar(id_):
        conn = _conn()
        try:
            res = db.restaurar_lixeira(conn, id_)
            _audit(conn, f"LIXEIRA_RESTAURAR lix={id_} -> {res}")
        finally:
            conn.close()
        flash("Item restaurado." if res else "Não foi possível restaurar.", "success" if res else "warning")
        return redirect(url_for("lixeira"))

    @app.route("/admin/lixeira/<int:id_>/descartar", methods=["POST"])
    @auth.admin_required
    def lixeira_descartar(id_):
        conn = _conn()
        db.descartar_lixeira(conn, id_)
        _audit(conn, f"LIXEIRA_DESCARTAR lix={id_}")
        conn.close()
        flash("Item removido definitivamente da lixeira.", "info")
        return redirect(url_for("lixeira"))

    # ── Kits: criação fixa (Central de Cadastros) ─────────────────
    @app.route("/cadastros/kits")
    @auth.login_required
    @auth.perm_required('cadastros')
    def cadastros_kits():
        conn = _conn()
        kits_list = db.get_kits(conn)
        conn.close()
        return render_template("cadastros_kits.html", kits=kits_list)

    @app.route("/cadastros/kits/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('cadastros')
    def cadastros_kit_novo():
        conn = _conn()
        if request.method == "POST":
            form_data = request.form.to_dict()
            itens = []
            for estoque_item in db.get_estoque(conn):
                from helpers import _safe_int
                qty = _safe_int(request.form.get(f"estoque_{estoque_item['id']}"))
                if qty > 0:
                    itens.append({"tipo": "Estoque", "item_id": estoque_item["id"],
                                  "item_nome": estoque_item["produto"], "quantidade": qty})
            db.insert_kit(conn, form_data, itens)
            _audit(conn, f"KIT_CRIAR nome={form_data.get('nome','?')} itens={len(itens)}")
            flash("Kit criado! Os itens são fixos e não poderão ser alterados.", "success")
            conn.close()
            return redirect(url_for("cadastros_kits"))
        estoque_list = db.get_estoque(conn)
        conn.close()
        return render_template("form_kit.html", item=None, acao="Criar",
                               estoque=estoque_list)

    @app.route("/cadastros/kits/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_kit(id_):
        conn = _conn()
        try:
            kit = db.get_kit(conn, id_)
            if not kit:
                flash("Kit não encontrado.", "warning")
                return redirect(url_for("cadastros_kits"))
            db.delete_kit(conn, id_, session.get('nome', ''))
            _audit(conn, f"KIT_EXCLUIR id={id_} nome={kit.get('nome','?')}")
            flash(f"Kit '{kit.get('nome','')}' excluído.", "success")
        finally:
            conn.close()
        return redirect(url_for("cadastros_kits"))

    @app.route("/setup")
    @auth.admin_required
    def setup():
        conn      = _conn()
        users     = db.get_usuarios(conn)
        logs      = db.get_access_log(conn, limit=30)
        pendentes = db.get_usuarios_pendentes(conn)
        online_ids       = db.get_online_user_ids(conn, minutes=5)
        active_sessions  = db.get_all_sessions_with_user(conn, limit=100)
        current_token    = session.get('session_token', '')
        conn.close()
        return render_template("setup.html",
                               usuarios=users, logs=logs, pendentes=pendentes,
                               online_ids=online_ids,
                               active_sessions=active_sessions,
                               current_session_token=current_token)

    @app.route("/admin/sessoes/encerrar/<int:session_id>", methods=["POST"])
    @auth.admin_required
    def admin_encerrar_sessao(session_id):
        """Admin força logout de uma sessão específica.
        Próxima request da sessão alvo será expulsa via _check_session."""
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT user_id, ip, session_token FROM user_sessions WHERE id=?",
                (session_id,)
            ).fetchone()
            if not row:
                flash("Sessão não encontrada (pode já ter sido encerrada).", "warning")
                return redirect(url_for("setup"))
            # Permite encerrar a própria sessão também — admin sabe o que faz
            removed = db.delete_session_by_id(conn, session_id, owner_user_id=None)
            if removed:
                _audit(conn, f"FORCE_LOGOUT session_id={session_id} user_id={row['user_id']} ip={row['ip']}")
                flash(f"Sessão #{session_id} encerrada.", "success")
                # Se admin matou a própria sessão atual, limpa cookie local também
                if row['session_token'] == session.get('session_token'):
                    session.clear()
                    return redirect(url_for("login"))
            else:
                flash("Não foi possível encerrar a sessão.", "error")
        finally:
            conn.close()
        return redirect(url_for("setup"))

    # ── Exportação CSV ────────────────────────────────────────────
    @app.route("/exportar/ferramentas")
    @auth.login_required
    @auth.perm_required('ferramentas')
    def exportar_ferramentas():
        return _exportar_handler(
            db.get_ferramentas,
            ["ID", "Ferramenta", "Marca", "Status", "Local", "Responsável",
             "Observações", "Cadastro"],
            lambda i: [i["id"], i["label"], i.get("marca", ""), i["status"],
                       i["local"], i["responsavel_nome"], i["observacoes"],
                       i.get("data_cadastro", "")],
            "ferramentas.csv",
        )

    @app.route("/exportar/estoque")
    @auth.login_required
    @auth.perm_required('estoque')
    def exportar_estoque():
        return _exportar_handler(
            db.get_estoque,
            ["ID", "Produto", "Categoria", "Unidade", "Quantidade", "Mínimo",
             "Preço Unit.", "Total", "Fornecedor"],
            lambda i: [i["id"], i["produto"], i["categoria"], i["unidade"],
                       i["quantidade"], i["estoque_min"], i["preco_unit"],
                       round(float(i["quantidade"] or 0) * float(i["preco_unit"] or 0), 2),
                       i["fornecedor"]],
            "estoque.csv",
        )

    @app.route("/exportar/obras")
    @auth.login_required
    @auth.perm_required('obras')
    def exportar_obras():
        return _exportar_handler(
            db.get_obras,
            ["ID", "Obra", "Cliente", "Endereço", "Status", "Início", "Fim",
             "Valor", "Equipe"],
            lambda i: [i["id"], i["nome"], i["cliente"], i["endereco"], i["status"],
                       i["data_inicio"], i["data_fim"], i["valor"], i["equipe"]],
            "obras.csv",
        )

    @app.route("/exportar/funcionarios")
    @auth.login_required
    @auth.perm_required('funcionarios')
    def exportar_funcionarios():
        return _exportar_handler(
            db.get_funcionarios,
            ["ID", "Nome", "Função", "Telefone", "E-mail", "Status", "Admissão"],
            lambda i: [i["id"], i["nome"], i.get("funcao", ""), i.get("telefone", ""),
                       i.get("email", ""), i["status"], i.get("data_admissao", "")],
            "funcionarios.csv",
        )

    @app.route("/exportar/movimentacoes")
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def exportar_movimentacoes():
        return _exportar_handler(
            db.get_movimentacoes,
            ["ID", "Ferramenta", "Origem", "Destino", "Responsável", "Data",
             "Retorno Prev.", "Status", "Lote"],
            lambda m: [m["id"], m.get("ferramenta_desc", ""), m.get("origem", ""),
                       m.get("destino", ""), m.get("responsavel_nome", ""), m.get("data", ""),
                       m.get("data_retorno", ""), m.get("status", ""), m.get("lote_id", "")],
            "movimentacoes.csv",
        )

    @app.route("/exportar/pedidos")
    @auth.login_required
    @auth.perm_required('relatorios')
    def exportar_pedidos():
        return _exportar_handler(
            db.get_pedidos,
            ["ID", "Solicitante", "Obra/Destino", "Data", "Conclusão", "Status",
             "Itens", "Criado por"],
            lambda p: [p["id"], p.get("solicitante", ""), p.get("obra", ""),
                       p.get("data_pedido", ""), p.get("data_conclusao", ""),
                       p.get("status", ""), p.get("total_itens", 0), p.get("criado_por", "")],
            "pedidos.csv",
        )
