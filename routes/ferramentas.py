"""routes.ferramentas — CRUD ferramentas + componentes + manutenções + categorias/marcas."""
from flask import render_template, request, redirect, url_for, flash

import database as db
import auth
from helpers import _conn, _audit, _not_found, _handle_lista_simples


def register(app):

    @app.route("/ferramentas")
    @auth.login_required
    @auth.view_required('ferramentas')
    def ferramentas():
        conn   = _conn()
        filtro = request.args.get("filtro", "")
        status = request.args.get("status", "")
        items  = db.get_ferramentas(conn, filtro=filtro, status=status)
        pendencias = db.get_pendencias_ferramentas(conn)  # ferramentas não devolvidas
        conn.close()
        return render_template("ferramentas.html", items=items, filtro=filtro,
                               status_filtro=status, pendencias=pendencias)

    @app.route("/ferramentas/<int:id_>/nao-devolvida", methods=["POST"])
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def ferramenta_nao_devolvida(id_):
        # Registra/limpa pendência de uma ferramenta Em Uso (não voltou).
        conn = _conn()
        valor = request.form.get("valor", "1") == "1"
        mudou = db.marcar_nao_devolvida_ferramenta(conn, id_, valor)
        _audit(conn, f"FERR_NAO_DEVOLVIDA ferr={id_} valor={valor} mudou={mudou}")
        conn.close()
        if not mudou:
            flash("Ferramenta não está em uso — nada alterado.", "warning")
        else:
            flash("Pendência registrada." if valor else "Pendência removida.", "info")
        return redirect(url_for("ferramentas", status="Em Uso"))

    @app.route("/ferramentas/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def nova_ferramenta():
        conn = _conn()
        try:
            if request.method == "POST":
                try:
                    db.insert_ferramenta(conn, request.form.to_dict())
                    flash("Ferramenta cadastrada!", "success")
                    return redirect(url_for("ferramentas"))
                except ValueError as e:
                    flash(str(e), "error")
            funcs  = db.get_funcionarios(conn, status="Ativo")
            locais = db.locais_disponiveis(conn)
            tipos  = db.get_categorias_ferramenta(conn)
            marcas = db.get_marcas_ferramenta(conn)
            return render_template("form_ferramenta.html", item=None, acao="Nova",
                                   tipos=tipos, marcas=marcas,
                                   funcionarios=funcs, locais=locais)
        finally:
            conn.close()

    @app.route("/ferramentas/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def editar_ferramenta(id_):
        conn = _conn()
        item = db.get_ferramenta(conn, id_)
        if not item:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        if request.method == "POST":
            form_data = request.form.to_dict()
            changes = []
            if form_data.get("status") != item.get("status"):
                changes.append(f"status {item.get('status')}→{form_data.get('status')}")
            if str(form_data.get("responsavel_id", "")) != str(item.get("responsavel_id") or ""):
                changes.append(f"resp #{item.get('responsavel_id') or '?'}→#{form_data.get('responsavel_id') or '?'}")
            if form_data.get("local") != item.get("local"):
                changes.append(f"local {item.get('local')}→{form_data.get('local')}")
            db.update_ferramenta(conn, id_, form_data)
            if changes:
                _audit(conn, f"EDIT ferramenta id={id_} {item.get('label','?')}: {'; '.join(changes)}")
            flash("Ferramenta atualizada!", "success")
            conn.close()
            return redirect(url_for("ferramentas"))
        funcs  = db.get_funcionarios(conn, status="Ativo")
        locais = db.locais_disponiveis(conn)
        tipos  = db.get_categorias_ferramenta(conn)
        marcas = db.get_marcas_ferramenta(conn)
        refs   = db.count_ferramenta_refs(conn, id_)
        conn.close()
        return render_template("form_ferramenta.html", item=item, acao="Editar",
                               tipos=tipos, marcas=marcas,
                               funcionarios=funcs, locais=locais, refs=refs)

    @app.route("/ferramentas/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_ferramenta(id_):
        """Admin-only. Preserva manutenções concluídas como histórico."""
        conn = _conn()
        try:
            try:
                summary = db.delete_ferramenta(conn, id_)
            except ValueError as e:
                flash(str(e), "warning")
                return redirect(url_for("ferramentas"))
            r = summary['removed']
            p = summary['preserved']
            _audit(conn, (f"DELETE ferramenta id={id_} {summary['label']} "
                          f"+cascade(comp={r['componentes']},mov={r['movimentacoes']}) "
                          f"+preserva_manut={p['manutencoes']}"))
            flash((f"Ferramenta '{summary['label']}' excluida. "
                   f"Removidos: {r['componentes']} componente(s) e "
                   f"{r['movimentacoes']} movimentacao(oes). "
                   f"Preservadas: {p['manutencoes']} manutencao(oes)."), "success")
        except Exception as e:
            import logging
            logging.exception("delete ferramenta falhou")
            flash(f"Erro ao excluir: {type(e).__name__}", "error")
        finally:
            conn.close()
        return redirect(url_for("ferramentas"))

    # ── Componentes ───────────────────────────────────────────────
    @app.route("/ferramentas/<int:id_>/componentes")
    @auth.login_required
    @auth.view_required('ferramentas')
    def ver_componentes(id_):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, id_)
        if not ferramenta:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        componentes = db.get_componentes(conn, id_)
        conn.close()
        return render_template("componentes.html", ferramenta=ferramenta,
                               componentes=componentes)

    @app.route("/ferramentas/<int:ferramenta_id>/componentes/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def novo_componente(ferramenta_id):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, ferramenta_id)
        if not ferramenta:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        if request.method == "POST":
            db.insert_componente(conn, ferramenta_id, request.form.to_dict())
            flash("Componente adicionado!", "success")
            conn.close()
            return redirect(url_for("ver_componentes", id_=ferramenta_id))
        conn.close()
        return render_template("form_componente.html", ferramenta=ferramenta,
                               item=None, acao="Novo")

    @app.route("/componentes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def editar_componente(id_):
        conn = _conn()
        comp = db.get_componente(conn, id_)
        if not comp:
            return _not_found("Componente não encontrado.", "ferramentas", conn)
        ferramenta = db.get_ferramenta(conn, comp.get("ferramenta_id", 0))
        if not ferramenta:
            return _not_found("Ferramenta do componente não existe mais.", "ferramentas", conn)
        if request.method == "POST":
            db.update_componente(conn, id_, request.form.to_dict())
            flash("Componente atualizado!", "success")
            conn.close()
            return redirect(url_for("ver_componentes", id_=comp["ferramenta_id"]))
        conn.close()
        return render_template("form_componente.html", ferramenta=ferramenta,
                               item=comp, acao="Editar")

    # ── Manutenções ───────────────────────────────────────────────
    @app.route("/manutencoes")
    @auth.login_required
    @auth.perm_required('ferramentas')
    def manutencoes():
        conn = _conn()
        # Pendências nunca são paginadas: nenhuma máquina pode perder o botão
        # de conclusão quando o histórico crescer. Só os encerrados têm limite.
        abertas = db.get_manutencoes(conn, status="Em Manutenção", limit=None)
        concluidas = db.get_manutencoes(conn, status="Concluida", limit=100)
        conn.close()
        return render_template("manutencoes.html", abertas=abertas,
                               concluidas=concluidas, limite_historico=100)

    @app.route("/ferramentas/<int:id_>/manutencao/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def nova_manutencao(id_):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, id_)
        if not ferramenta:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        if request.method == "POST":
            try:
                db.insert_manutencao(conn, {"ferramenta_id": id_})
            except db.ValidationError as e:
                conn.close()
                flash(str(e), "error")
                return redirect(url_for("ferramentas"))
            _audit(conn, f"MANUT_ENVIO ferr={id_} {ferramenta.get('label', '?')}")
            conn.close()
            flash(f"{ferramenta['label']} enviada para manutenção.", "success")
            return redirect(url_for("manutencoes"))
        conn.close()
        return render_template("form_manutencao.html", ferramenta=ferramenta)

    @app.route("/manutencoes/<int:id_>/concluir", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def concluir_manutencao(id_):
        conn = _conn()
        manutencao = db.get_manutencao(conn, id_)
        if not manutencao:
            return _not_found("Manutenção não encontrada.", "manutencoes", conn)
        if manutencao.get("status") == "Concluida":
            conn.close()
            flash("Esta manutenção já foi concluída.", "warning")
            return redirect(url_for("manutencoes"))
        if request.method == "POST":
            form_data = request.form.to_dict()
            try:
                db.concluir_manutencao(conn, id_, form_data)
            except db.ValidationError as e:
                conn.close()
                flash(str(e), "error")
                return redirect(url_for("concluir_manutencao", id_=id_))
            _audit(conn, (f"MANUT_CONCLUIR id={id_} ferr={manutencao.get('ferramenta_id')} "
                          f"custo={form_data.get('custo', '')}"))
            conn.close()
            flash("Manutenção concluída — dados registrados e ferramenta liberada.", "success")
            return redirect(url_for("manutencoes"))
        conn.close()
        return render_template("concluir_manutencao.html", manutencao=manutencao)

    # ── Listas simples: categorias + marcas ───────────────────────
    @app.route("/ferramentas/categorias", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def categorias_ferramenta():
        return _handle_lista_simples(
            db.get_categorias_ferramenta, db.insert_categoria_ferramenta,
            db.delete_categoria_ferramenta,
            singular="Categoria", plural="Categorias",
            endpoint="categorias_ferramenta", icon="fa-tags",
        )

    @app.route("/ferramentas/marcas", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('ferramentas')
    def marcas_ferramenta():
        return _handle_lista_simples(
            db.get_marcas_ferramenta, db.insert_marca_ferramenta,
            db.delete_marca_ferramenta,
            singular="Marca", plural="Marcas",
            endpoint="marcas_ferramenta", icon="fa-trademark",
        )
