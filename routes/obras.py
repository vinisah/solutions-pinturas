"""routes.obras — CRUD de obras."""
from flask import render_template, request, redirect, url_for, flash

import database as db
import auth
from helpers import _conn, _not_found, _delete_handler


def register(app):

    @app.route("/obras")
    @auth.login_required
    @auth.perm_required('obras')
    def obras():
        conn   = _conn()
        filtro = request.args.get("status", "")
        items  = db.get_obras(conn, filtro_status=filtro)
        funcs  = db.get_funcionarios(conn, status="Ativo")
        conn.close()
        return render_template("obras.html", items=items, filtro=filtro,
                               funcionarios=funcs)

    @app.route("/obras/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('obras')
    def nova_obra():
        conn = _conn()
        if request.method == "POST":
            db.insert_obra(conn, request.form.to_dict())
            flash("Obra cadastrada!", "success")
            conn.close()
            return redirect(url_for("obras"))
        funcs = db.get_funcionarios(conn, status="Ativo")
        clientes_ = db.get_clientes(conn, somente_ativos=True)
        equipes_ = db.get_equipes(conn, somente_ativas=True)
        conn.close()
        return render_template("form_obra.html", item=None, acao="Nova",
                               funcionarios=funcs, clientes=clientes_,
                               equipes=equipes_)

    @app.route("/obras/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('obras')
    def editar_obra(id_):
        conn = _conn()
        item = db.get_obra(conn, id_)
        if not item:
            return _not_found("Obra não encontrada.", "obras", conn)
        if request.method == "POST":
            db.update_obra(conn, id_, request.form.to_dict())
            flash("Obra atualizada!", "success")
            conn.close()
            return redirect(url_for("obras"))
        funcs = db.get_funcionarios(conn, status="Ativo")
        clientes_ = db.get_clientes(conn, somente_ativos=True)
        equipes_ = db.get_equipes(conn, somente_ativas=True)
        conn.close()
        return render_template("form_obra.html", item=item, acao="Editar",
                               funcionarios=funcs, clientes=clientes_,
                               equipes=equipes_)

    @app.route("/obras/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_obra(id_):
        return _delete_handler(
            db.get_obra, db.delete_obra, id_,
            label_field='nome', audit_kind='obra',
            not_found_msg="Obra não encontrada.",
            success_label="Obra", redirect_endpoint="obras",
        )
