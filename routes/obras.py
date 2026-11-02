"""routes.obras. CRUD de obras."""
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _not_found
from exceptions import ValidationError
from formularios import validar_operacao


def register(app):

    @app.route('/obras/historico')
    @auth.login_required
    @auth.permission_required('obras.ver')
    def historico_obras():
        from services.obras import consultar_eventos
        conn = _conn()
        try:
            try:
                eventos, tem_mais = consultar_eventos(conn, request.args.get('obra'), request.args.get('antes'))
                if not auth.can('obras.financeiro'):
                    for evento in eventos:
                        for lado in ('antes', 'depois'):
                            evento[lado].pop('valor', None)
            except ValidationError as error:
                return str(error), 400
        finally:
            conn.close()
        return render_template('historico_obras.html', eventos=eventos, tem_mais=tem_mais,
                               obra=request.args.get('obra'), antes=request.args.get('antes'))

    @app.route("/obras")
    @auth.login_required
    @auth.permission_required('obras.ver')
    def obras():
        conn   = _conn()
        filtro = request.args.get("status", "")
        items  = db.get_obras(conn, filtro_status=filtro)
        selecionada = request.args.get('obra', type=int)
        if selecionada is not None:
            items = [i for i in items if i['id'] == selecionada]
        if not auth.can('obras.financeiro'):
            items = [{k:v for k,v in i.items() if k != 'valor'} for i in items]
        funcs  = db.get_funcionarios(conn, status="Ativo")
        conn.close()
        return render_template("obras.html", items=items, filtro=filtro,
                               funcionarios=funcs)

    @app.route("/obras/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('obras.gerenciar')
    def nova_obra():
        conn = _conn()
        item = None
        if request.method == "POST":
            item = request.form.to_dict()
            if not auth.can('obras.financeiro'):
                item.pop('valor', None)
            try:
                db.insert_obra(conn, item, chave=validar_operacao(), quem=session.get('nome', ''))
                flash("Obra cadastrada!", "success")
                conn.close()
                return redirect(url_for("obras"))
            except ValidationError as error:
                conn.rollback()
                flash(str(error), "error")
        funcs = db.get_funcionarios(conn, status="Ativo")
        clientes_ = db.get_clientes(conn)
        equipes_ = db.get_equipes(conn)
        conn.close()
        return render_template("form_obra.html", item=item, acao="Nova",
                               funcionarios=funcs, clientes=clientes_,
                               equipes=equipes_)

    @app.route("/obras/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('obras.gerenciar')
    def editar_obra(id_):
        conn = _conn()
        item = db.get_obra(conn, id_)
        if not item:
            return _not_found("Obra não encontrada.", "obras", conn)
        if request.method == "POST":
            dados = request.form.to_dict()
            if not auth.can('obras.financeiro'):
                dados.pop('valor', None)
            item = {**item, **dados}
            try:
                db.update_obra(conn, id_, item, versao=request.form.get('versao', ''), quem=session.get('nome', ''))
                flash("Obra atualizada!", "success")
                conn.close()
                return redirect(url_for("obras"))
            except ValidationError as error:
                conn.rollback()
                flash(str(error), "error")
        funcs = db.get_funcionarios(conn, status="Ativo")
        clientes_ = db.get_clientes(conn)
        equipes_ = db.get_equipes(conn)
        conn.close()
        return render_template("form_obra.html", item=item, acao="Editar",
                               funcionarios=funcs, clientes=clientes_,
                               equipes=equipes_)

    @app.route("/obras/excluir/<int:id_>", methods=["POST"])
    @auth.permission_required('obras.excluir')
    def excluir_obra(id_):
        conn = _conn()
        try:
            try:
                db.delete_obra(conn, id_, quem=session.get('nome', ''))
            except ValidationError as error:
                flash(str(error), 'error')
            else:
                flash('Obra e setores enviados para a lixeira. É possível restaurá-los.', 'success')
        finally:
            conn.close()
        return redirect(url_for('obras'))
