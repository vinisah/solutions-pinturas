"""routes.estoque — CRUD estoque + entrada/saída/histórico."""
from flask import render_template, request, redirect, url_for, flash

import database as db
import auth
from helpers import _conn, _not_found, _delete_handler, _estoque_movimento_handler, _safe_float


def register(app):

    def _endpoint_tipo(tipo_item):
        return {
            "EPI": "estoque_epis", "Uniforme": "estoque_uniformes"
        }.get(tipo_item, "estoque")

    def _listar(tipo_item, titulo, subtitulo, icone):
        conn   = _conn()
        filtro = request.args.get("filtro", "")
        items  = db.get_estoque(conn, filtro=filtro, tipo_item=tipo_item)
        valor_total = sum(round(_safe_float(i["quantidade"]) * _safe_float(i["preco_unit"]), 2)
                          for i in items)
        movimentos = [m for m in db.get_estoque_movimentos(conn, limit=200)
                       if (m.get("item_tipo") or "Estoque") == tipo_item][:50]
        conn.close()
        return render_template(
            "estoque.html", items=items, filtro=filtro, valor_total=valor_total,
            movimentos=movimentos, tipo_item=tipo_item, titulo=titulo,
            subtitulo=subtitulo, icone=icone, endpoint_lista=_endpoint_tipo(tipo_item)
        )

    @app.route("/estoque")
    @auth.login_required
    @auth.view_required('estoque')
    def estoque():
        return _listar("Estoque", "Estoque", "Materiais e insumos gerais", "fa-warehouse")

    @app.route("/estoque/epis")
    @auth.login_required
    @auth.view_required('estoque')
    def estoque_epis():
        return _listar("EPI", "EPI", "Equipamentos de proteção com CA controlado", "fa-shield-halved")

    @app.route("/estoque/uniformes")
    @auth.login_required
    @auth.view_required('estoque')
    def estoque_uniformes():
        return _listar("Uniforme", "Uniformes", "Peças controladas por tamanho e funcionário", "fa-shirt")

    @app.route("/estoque/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def novo_estoque():
        conn = _conn()
        if request.method == "POST":
            dados = request.form.to_dict()
            db.insert_estoque(conn, dados)
            flash("Item adicionado ao estoque!", "success")
            conn.close()
            return redirect(url_for(_endpoint_tipo(dados.get("tipo_item"))))
        tipo_item = request.args.get("tipo", "Estoque")
        if tipo_item not in db.TIPOS_ESTOQUE:
            tipo_item = "Estoque"
        conn.close()
        return render_template("form_estoque.html", item=None, acao="Novo", tipo_item=tipo_item)

    @app.route("/estoque/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('estoque')
    def editar_estoque(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        if not item:
            return _not_found("Item não encontrado.", "estoque", conn)
        if request.method == "POST":
            dados = request.form.to_dict()
            db.update_estoque(conn, id_, dados)
            flash("Item atualizado!", "success")
            conn.close()
            return redirect(url_for(_endpoint_tipo(dados.get("tipo_item"))))
        conn.close()
        return render_template("form_estoque.html", item=item, acao="Editar",
                               tipo_item=item.get("tipo_item") or "Estoque")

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
                               historico=historico,
                               voltar_endpoint=_endpoint_tipo(item.get("tipo_item")))

    @app.route("/estoque/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_estoque(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        conn.close()
        return _delete_handler(
            db.get_estoque_item, db.delete_estoque, id_,
            label_field='produto', audit_kind='estoque',
            not_found_msg="Item não encontrado.",
            success_label="Item", redirect_endpoint=_endpoint_tipo(
                (item or {}).get("tipo_item")
            ),
        )
