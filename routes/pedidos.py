"""routes.pedidos. CRUD pedidos + iniciar/concluir/cancelar."""
from flask import render_template, request, redirect, url_for, flash, session, jsonify

import database as db
import auth
from helpers import _conn, _audit, _safe_int
from constants import PedidoItemStatus
from exceptions import ValidationError
from formularios import validar_operacao


def register(app):

    @app.route("/pedidos")
    @auth.login_required
    @auth.permission_required('pedidos.ver')
    def pedidos():
        conn = _conn()
        status_filtro = request.args.get("status", "")
        lista = db.get_pedidos(conn, status_filtro if status_filtro else None)
        todos = db.get_pedidos(conn, None)
        conn.close()
        contadores = {"Pendente": 0, "Em Separação": 0, "Concluído": 0,
                      "Concluído c/ Faltas": 0, "Não Atendido": 0,
                      "Cancelado": 0, "Todos": len(todos)}
        for pedido in todos:
            status = pedido.get("status", "")
            if status in contadores:
                contadores[status] += 1
        return render_template("pedidos.html", pedidos=lista,
                               status_filtro=status_filtro, contadores=contadores)

    @app.route("/pedidos/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('pedidos.operar')
    def novo_pedido():
        conn = _conn()
        try:
            if request.method == "POST":
                solicitante    = request.form.get("solicitante", "").strip()
                funcionario_id = _safe_int(request.form.get("funcionario_id", ""), None)
                obra_id        = _safe_int(request.form.get("obra_id", ""), None)
                observacoes    = request.form.get("observacoes", "").strip()
                nomes       = request.form.getlist("item_nome[]")
                quantidades = request.form.getlist("item_qtd[]")
                unidades    = request.form.getlist("item_unidade[]")
                tipos       = request.form.getlist("item_tipo[]")
                item_ids    = request.form.getlist("item_id[]")
                if not solicitante:
                    flash("Informe o nome do solicitante.", "error")
                elif not db._obra_id_valida(conn, obra_id):
                    flash("Selecione a obra do pedido (centro de custo).", "error")
                elif not any(n.strip() for n in nomes):
                    flash("Adicione pelo menos um item ao pedido.", "error")
                else:
                    obra_nome = (db.get_obra(conn, obra_id) or {}).get("nome", "")
                    itens = []
                    for i, nome in enumerate(nomes):
                        nome = nome.strip()
                        if not nome:
                            continue
                        itens.append({
                            "nome":       nome,
                            "quantidade": quantidades[i] if i < len(quantidades) else 1,
                            "unidade":    unidades[i] if i < len(unidades) else "UN",
                            "tipo":       tipos[i]    if i < len(tipos)    else "outro",
                            "item_id":    _safe_int(item_ids[i], None) if i < len(item_ids) else None,
                        })
                    try:
                        pid = db.criar_pedido(conn, solicitante, funcionario_id, obra_nome,
                                              observacoes, itens, session.get("nome", ""),
                                              obra_id=obra_id, chave=validar_operacao())
                    except ValidationError as exc:
                        flash(str(exc), "error")
                    else:
                        flash(f"Pedido #{pid} criado com sucesso!", "success")
                        return redirect(url_for("pedido_detalhe", id_=pid))
            funcs   = db.get_funcionarios(conn)
            obras   = db.get_obras(conn)
            estoque = db.get_estoque(conn)
            return render_template("form_pedido.html", funcionarios=funcs,
                                   obras=obras, estoque_itens=estoque)
        finally:
            conn.close()

    @app.route("/pedidos/<int:id_>")
    @auth.login_required
    @auth.permission_required('pedidos.ver')
    def pedido_detalhe(id_):
        conn = _conn()
        pedido = db.get_pedido(conn, id_)
        conn.close()
        if not pedido:
            flash("Pedido não encontrado.", "error")
            return redirect(url_for("pedidos"))
        return render_template("pedido_detalhe.html", pedido=pedido)

    @app.route("/pedidos/<int:id_>/iniciar", methods=["POST"])
    @auth.login_required
    @auth.permission_required('pedidos.atender')
    def pedido_iniciar(id_):
        conn = _conn()
        ok = db.pedido_iniciar_separacao(conn, id_)
        conn.close()
        if ok:
            flash("Pedido em separação.", "success")
        else:
            flash("Pedido não estava pendente.", "info")
        return redirect(url_for("pedido_detalhe", id_=id_))

    @app.route("/pedidos/<int:id_>/concluir", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('pedidos.atender')
    def pedido_concluir(id_):
        conn = _conn()
        pedido = db.get_pedido(conn, id_)
        if not pedido:
            conn.close()
            flash("Pedido não encontrado.", "error")
            return redirect(url_for("pedidos"))
        if request.method == "POST":
            confirmacoes = []
            for item in pedido["itens"]:
                item_id      = item["id"]
                item_status  = request.form.get(f"status_{item_id}")
                qty_atendida = request.form.get(f"qtd_atendida_{item_id}", "")
                motivo       = request.form.get(f"motivo_{item_id}", "").strip()
                confirmacoes.append({
                    "item_id":             item_id,
                    "status_item":         item_status,
                    "quantidade_atendida": qty_atendida,
                    "motivo_falta":        motivo if item_status != PedidoItemStatus.ATENDIDO else None,
                    "motivo_sem_estoque": request.form.get(f"origem_{item_id}", "").strip(),
                })
            try:
                status_final = db.confirmar_itens_pedido(
                    conn, id_, confirmacoes, usuario=session.get("nome", "Sistema"),
                    chave=validar_operacao(),
                    obra_id=_safe_int(request.form.get("obra_id"), None),
                    funcionario_id=_safe_int(request.form.get("funcionario_id"), None))
            except ValidationError as exc:
                flash(str(exc), "error")
            else:
                conn.close()
                flash(f"Pedido #{id_} concluído. {status_final}.", "success")
                return redirect(url_for("pedido_detalhe", id_=id_))
        if pedido['status'] not in ('Pendente', 'Em Separação'):
            conn.close()
            flash('Este pedido já está encerrado. Consulte o histórico da entrega.', 'info')
            return redirect(url_for('pedido_detalhe', id_=id_))
        obras = db.get_obras(conn)
        funcionarios = db.get_funcionarios(conn)
        conn.close()
        return render_template("pedido_concluir.html", pedido=pedido, obras=obras, funcionarios=funcionarios)

    @app.route("/pedidos/<int:id_>/cancelar", methods=["POST"])
    @auth.login_required
    @auth.permission_required('pedidos.atender')
    def pedido_cancelar(id_):
        conn = _conn()
        if db.cancelar_pedido(conn, id_):
            flash(f"Pedido #{id_} cancelado.", "warning")
        else:
            flash("Este pedido não pode ser cancelado.", "error")
        conn.close()
        return redirect(url_for("pedidos"))

    @app.route("/pedidos/<int:id_>/excluir", methods=["POST"])
    @auth.permission_required('pedidos.excluir')
    def excluir_pedido(id_):
        conn = _conn()
        try:
            pedido = db.get_pedido(conn, id_)
            if pedido:
                db.delete_pedido(conn, id_)
                _audit(conn, f"DELETE pedido id={id_}")
                flash(f"Pedido #{id_} excluído.", "success")
        except ValidationError as exc:
            flash(str(exc), "error")
        finally:
            conn.close()
        return redirect(url_for("pedidos"))

    @app.route("/api/pedidos/buscar_item")
    @auth.login_required
    @auth.permission_required('pedidos.operar')
    def api_buscar_item_pedido():
        """Retorna itens de estoque para autocomplete no formulário de pedido."""
        q = request.args.get("q", "").strip()
        conn = _conn()
        # Filtra no SQL (get_estoque já monta unaccent+LIKE) em vez de carregar
        # todo o estoque e filtrar em Python a cada tecla. Bônus: agora acha
        # também por categoria e sem depender de acento.
        if q:
            rows = db.get_estoque(conn, filtro=q, limit=10)
        else:
            rows = db.get_estoque(conn, limit=20)
        conn.close()
        return jsonify([{"id": r["id"], "nome": r["produto"],
                         "unidade": r["unidade"], "qtd": r["quantidade"]} for r in rows])
