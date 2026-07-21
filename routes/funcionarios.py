"""routes.funcionarios — CRUD funcionários + análise."""
from flask import render_template, request, redirect, url_for, flash

import database as db
import auth
from helpers import _conn, _not_found, _delete_handler


def register(app):

    @app.route("/funcionarios")
    @auth.login_required
    @auth.perm_required('funcionarios')
    def funcionarios():
        conn   = _conn()
        filtro = request.args.get("filtro", "")
        items  = db.get_funcionarios(conn, filtro=filtro)
        conn.close()
        return render_template("funcionarios.html", items=items, filtro=filtro)

    @app.route("/funcionarios/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('funcionarios')
    def novo_funcionario():
        conn = _conn()
        if request.method == "POST":
            db.insert_funcionario(conn, request.form.to_dict())
            flash("Funcionário cadastrado!", "success")
            conn.close()
            return redirect(url_for("funcionarios"))
        conn.close()
        return render_template("form_funcionario.html", item=None, acao="Novo")

    @app.route("/funcionarios/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('funcionarios')
    def editar_funcionario(id_):
        conn = _conn()
        item = db.get_funcionario(conn, id_)
        if not item:
            return _not_found("Funcionário não encontrado.", "funcionarios", conn)
        if request.method == "POST":
            db.update_funcionario(conn, id_, request.form.to_dict())
            flash("Funcionário atualizado!", "success")
            conn.close()
            return redirect(url_for("funcionarios"))
        conn.close()
        return render_template("form_funcionario.html", item=item, acao="Editar")

    @app.route("/funcionarios/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_funcionario(id_):
        return _delete_handler(
            db.get_funcionario, db.delete_funcionario, id_,
            label_field='nome', audit_kind='funcionario',
            not_found_msg="Funcionário não encontrado.",
            success_label="Funcionário", redirect_endpoint="funcionarios",
        )

    @app.route("/analise-funcionarios")
    @auth.login_required
    @auth.perm_required('funcionarios')
    def analise_funcionarios():
        conn   = _conn()
        scores = db.get_analise(conn)
        conn.close()
        return render_template("analise.html", scores=scores)
