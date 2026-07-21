"""routes.estoque — CRUD estoque + entrada/saída/histórico."""
from flask import render_template, request, redirect, url_for, flash

import database as db
import auth
from helpers import _conn, _not_found, _delete_handler, _estoque_movimento_handler, _safe_float


def register(app):

    @app.route("/estoque")
    @auth.login_required
    @auth.view_required('estoque')
    def estoque():
        conn   = _conn()
        filtro = request.args.get("filtro", "")
        items  = db.get_estoque(conn, filtro=filtro)
        # Soma o valor JÁ arredondado por linha (casa com a coluna da tela) e usa
        # _safe_float (não quebra a página se houver dado de estoque não-numérico).
        valor_total = sum(round(_safe_float(i["quantidade"]) * _safe_float(i["preco_unit"]), 2)
                          for i in items)
        movimentos  = db.get_estoque_movimentos(conn, limit=50)
        conn.close()
        return render_template("estoque.html", items=items, filtro=filtro,
                               valor_total=valor_total, movimentos=movimentos)

    @app.route("/estoque/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def novo_estoque():
        conn = _conn()
        if request.method == "POST":
            db.insert_estoque(conn, request.form.to_dict())
            flash("Item adicionado ao estoque!", "success")
            conn.close()
            return redirect(url_for("estoque"))
        conn.close()
        return render_template("form_estoque.html", item=None, acao="Novo")

    @app.route("/estoque/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def editar_estoque(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        if not item:
            return _not_found("Item não encontrado.", "estoque", conn)
        if request.method == "POST":
            db.update_estoque(conn, id_, request.form.to_dict())
            flash("Item atualizado!", "success")
            conn.close()
            return redirect(url_for("estoque"))
        conn.close()
        return render_template("form_estoque.html", item=item, acao="Editar")

    @app.route("/estoque/<int:id_>/entrada", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def estoque_entrada(id_):
        return _estoque_movimento_handler(id_, 'entrada')

    @app.route("/estoque/<int:id_>/saida", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def estoque_saida(id_):
        return _estoque_movimento_handler(id_, 'saida')

    @app.route("/estoque/<int:id_>/historico")
    @auth.login_required
    @auth.perm_required('estoque')
    def estoque_historico(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        if not item:
            return _not_found("Item não encontrado.", "estoque", conn)
        historico = db.get_estoque_movimentos_item(conn, id_, 100)
        conn.close()
        return render_template("form_estoque_mov.html", item=item, tipo="Histórico",
                               historico=historico)

    @app.route("/estoque/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_estoque(id_):
        return _delete_handler(
            db.get_estoque_item, db.delete_estoque, id_,
            label_field='produto', audit_kind='estoque',
            not_found_msg="Item não encontrado.",
            success_label="Item", redirect_endpoint="estoque",
        )
