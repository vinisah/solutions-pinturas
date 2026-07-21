"""routes.diario — Diário de Obras + cadastros de clientes/equipes/setores.

Preenchimento mobile-first pelo encarregado; fluxo Rascunho → Enviado →
Aprovado/Correção; saída WhatsApp + PDF. Fotos: comprimidas no NAVEGADOR
(canvas JS) antes do upload — servidor só valida tamanho/extensão e salva
em static/uploads/diarios/<id>/ (dir excluído do deploy).
"""
import os
import secrets

from flask import (render_template, request, redirect, url_for, flash,
                   session, send_from_directory)

import database as db
import auth
from helpers import _conn, _audit, _not_found, _pdf_response
from exceptions import ValidationError
from constants import (DIARIO_STATUS, DIARIO_STATUS_AREA, DIARIO_CLIMA,
                       DIARIO_MAX_FOTOS, DIARIO_FOTO_MAX_BYTES,
                       DIARIO_TIPOS_PENDENCIA, DIARIO_CATEGORIAS_FOTO,
                       DIARIO_SETOR_STATUS, DIARIO_SERVICOS_PADRAO,
                       DIARIO_MATERIAIS_SUGERIDOS, DIARIO_CORES_SUGERIDAS)

_FOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _uploads_dir():
    """Pasta de fotos FORA de static/ — senão o Flask serviria /static/uploads/...
    sem login, furando o gate de permissão. Servida só via rota autenticada
    (diario_foto). Fica fora do deploy (raiz não está em UPLOAD_DIRS)."""
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "uploads", "diarios")
    os.makedirs(base, exist_ok=True)
    return base


def _form_filhos():
    """Extrai as listas-filhas dos arrays paralelos do form."""
    f = request.form
    servicos = [{"descricao": d, "local": l, "percentual": p or None, "obs": o}
                for d, l, p, o in zip(f.getlist("serv_desc"), f.getlist("serv_local"),
                                      f.getlist("serv_pct"), f.getlist("serv_obs"))]
    efetivo = [{"funcionario_id": fid or None, "nome": n, "funcao": fu,
                "hora_inicio": hi, "hora_fim": hf, "obs": ""}
               for fid, n, fu, hi, hf in zip(f.getlist("efe_fid"), f.getlist("efe_nome"),
                                             f.getlist("efe_funcao"), f.getlist("efe_hi"),
                                             f.getlist("efe_hf"))]
    materiais = [{"material": m, "quantidade": q, "unidade": u, "cor": c, "obs": ""}
                 for m, q, u, c in zip(f.getlist("mat_nome"), f.getlist("mat_qtd"),
                                       f.getlist("mat_un"), f.getlist("mat_cor"))]
    pendencias = [{"tipo": t, "descricao": de, "responsavel": r, "prazo": pz,
                   "status": st or "Aberta"}
                  for t, de, r, pz, st in zip(f.getlist("pen_tipo"), f.getlist("pen_desc"),
                                              f.getlist("pen_resp"), f.getlist("pen_prazo"),
                                              f.getlist("pen_status"))]
    return servicos, efetivo, materiais, pendencias


def _form_prefill():
    """Reconstrói um 'item' na forma que form_diario.html espera, a partir do
    que foi enviado — pra repopular a tela quando o salvamento falha (não perder
    o que o encarregado digitou). Sem 'id' (é rascunho não salvo)."""
    f = request.form
    servicos, efetivo, materiais, pendencias = _form_filhos()

    def _i(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _flag(k):
        v = f.get(k)
        return None if v in (None, "") else (1 if v in ("1", "on", "sim", "Sim") else 0)

    return {
        "obra_id": _i(f.get("obra_id")), "setor_id": _i(f.get("setor_id")),
        "equipe_id": _i(f.get("equipe_id")), "data": f.get("data", ""),
        "hora_inicio": f.get("hora_inicio", ""), "hora_fim": f.get("hora_fim", ""),
        "clima": f.get("clima", ""), "status_area": f.get("status_area", "Liberada"),
        "resumo": f.get("resumo", ""), "equipamentos": f.get("equipamentos", ""),
        "dds": _flag("dds"), "dds_tema": f.get("dds_tema", ""), "epis": _flag("epis"),
        "area_isolada": _flag("area_isolada") or 0,
        "trabalho_altura": 1 if "trabalho_altura" in f else 0,
        "plataforma": 1 if "plataforma" in f else 0,
        "andaime": 1 if "andaime" in f else 0,
        "escada": 1 if "escada" in f else 0,
        "houve_incidente": 1 if "houve_incidente" in f else 0,
        "obs_seguranca": f.get("obs_seguranca", ""),
        "sem_pendencias": 1 if "sem_pendencias" in f else 0,
        "servicos": [{"descricao": s["descricao"], "local_especifico": s["local"],
                      "percentual": s["percentual"], "observacoes": s["obs"]} for s in servicos],
        "efetivo": [{"funcionario_id": e["funcionario_id"], "nome": e["nome"],
                     "funcao_dia": e["funcao"], "hora_inicio": e["hora_inicio"],
                     "hora_fim": e["hora_fim"]} for e in efetivo],
        "materiais": [{"material": m["material"], "quantidade": m["quantidade"],
                       "unidade": m["unidade"], "cor": m["cor"]} for m in materiais],
        "pendencias": [{"tipo": p["tipo"], "descricao": p["descricao"],
                        "responsavel_solucao": p["responsavel"], "prazo": p["prazo"],
                        "status": p["status"]} for p in pendencias],
    }


def _setores_por_obra(conn):
    """{obra_id: [{id, nome}]} para o select dependente do form (JS)."""
    out = {}
    for r in conn.execute("SELECT id, obra_id, nome FROM obra_setores ORDER BY nome"):
        out.setdefault(str(r["obra_id"]), []).append({"id": r["id"], "nome": r["nome"]})
    return out


def _catalogos(conn):
    return {
        "obras": db.get_obras(conn),
        "setores_por_obra": _setores_por_obra(conn),
        "equipes": db.get_equipes(conn, somente_ativas=True),
        "funcionarios": db.get_funcionarios(conn, status="Ativo"),
        "servicos_padrao": DIARIO_SERVICOS_PADRAO,
        "tipos_pendencia": DIARIO_TIPOS_PENDENCIA,
        "categorias_foto": DIARIO_CATEGORIAS_FOTO,
        "climas": DIARIO_CLIMA,
        "status_area": DIARIO_STATUS_AREA,
        "materiais_sugeridos": DIARIO_MATERIAIS_SUGERIDOS,
        "cores_sugeridas": DIARIO_CORES_SUGERIDAS,
        "max_fotos": DIARIO_MAX_FOTOS,
    }


def register(app):

    # ── CLIENTES ─────────────────────────────────────────────────
    @app.route("/clientes")
    @auth.login_required
    @auth.view_required('diario')
    def clientes():
        conn = _conn()
        items = db.get_clientes(conn)
        conn.close()
        return render_template("clientes.html", items=items)

    @app.route("/clientes/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def novo_cliente():
        if request.method == "POST":
            conn = _conn()
            try:
                db.insert_cliente(conn, request.form.to_dict())
                _audit(conn, f"CLIENTE_NOVO {request.form.get('nome', '')}")
                flash("Cliente cadastrado!", "success")
            except ValidationError as e:
                flash(str(e), "error")
            conn.close()
            return redirect(url_for("clientes"))
        return render_template("form_cliente.html", item=None, acao="Novo")

    @app.route("/clientes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def editar_cliente(id_):
        conn = _conn()
        item = db.get_cliente(conn, id_)
        if not item:
            return _not_found("Cliente não encontrado.", "clientes", conn)
        if request.method == "POST":
            try:
                db.update_cliente(conn, id_, request.form.to_dict())
                flash("Cliente atualizado!", "success")
            except ValidationError as e:
                flash(str(e), "error")
            conn.close()
            return redirect(url_for("clientes"))
        conn.close()
        return render_template("form_cliente.html", item=item, acao="Editar")

    @app.route("/clientes/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_cliente(id_):
        conn = _conn()
        try:
            db.delete_cliente(conn, id_, session.get("username", ""))
            flash("Cliente excluído (guardado na lixeira).", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("clientes"))

    # ── EQUIPES ──────────────────────────────────────────────────
    @app.route("/equipes")
    @auth.login_required
    @auth.view_required('diario')
    def equipes():
        conn = _conn()
        items = db.get_equipes(conn)
        conn.close()
        return render_template("equipes.html", items=items)

    @app.route("/equipes/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def nova_equipe():
        conn = _conn()
        if request.method == "POST":
            try:
                membros = [int(x) for x in request.form.getlist("membros") if x.isdigit()]
                db.insert_equipe(conn, request.form.to_dict(), membros)
                _audit(conn, f"EQUIPE_NOVA {request.form.get('nome', '')}")
                flash("Equipe cadastrada!", "success")
            except (ValidationError, ValueError) as e:
                flash(str(e), "error")
            conn.close()
            return redirect(url_for("equipes"))
        funcs = db.get_funcionarios(conn, status="Ativo")
        conn.close()
        return render_template("form_equipe.html", item=None, acao="Nova",
                               funcionarios=funcs, membros_ids=[])

    @app.route("/equipes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def editar_equipe(id_):
        conn = _conn()
        item = db.get_equipe(conn, id_)
        if not item:
            return _not_found("Equipe não encontrada.", "equipes", conn)
        if request.method == "POST":
            try:
                membros = [int(x) for x in request.form.getlist("membros") if x.isdigit()]
                db.update_equipe(conn, id_, request.form.to_dict(), membros)
                flash("Equipe atualizada!", "success")
            except (ValidationError, ValueError) as e:
                flash(str(e), "error")
            conn.close()
            return redirect(url_for("equipes"))
        funcs = db.get_funcionarios(conn, status="Ativo")
        membros_ids = [m["funcionario_id"] for m in item["membros"]]
        conn.close()
        return render_template("form_equipe.html", item=item, acao="Editar",
                               funcionarios=funcs, membros_ids=membros_ids)

    @app.route("/equipes/excluir/<int:id_>", methods=["POST"])
    @auth.admin_required
    def excluir_equipe(id_):
        conn = _conn()
        try:
            db.delete_equipe(conn, id_, session.get("username", ""))
            flash("Equipe excluída (guardada na lixeira).", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("equipes"))

    # ── SETORES (por obra) ───────────────────────────────────────
    @app.route("/obras/<int:obra_id>/setores", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def obra_setores(obra_id):
        conn = _conn()
        obra = db.get_obra(conn, obra_id)
        if not obra:
            return _not_found("Obra não encontrada.", "obras", conn)
        if request.method == "POST":
            try:
                db.insert_setor(conn, obra_id, request.form.to_dict())
                flash("Setor adicionado!", "success")
            except ValidationError as e:
                flash(str(e), "error")
            conn.close()
            return redirect(url_for("obra_setores", obra_id=obra_id))
        setores = db.get_setores_obra(conn, obra_id)
        conn.close()
        return render_template("obra_setores.html", obra=obra, setores=setores,
                               status_opcoes=DIARIO_SETOR_STATUS)

    @app.route("/setores/<int:id_>/excluir", methods=["POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def excluir_setor(id_):
        conn = _conn()
        obra_id = request.form.get("obra_id", type=int)
        try:
            db.delete_setor(conn, id_)
            flash("Setor removido.", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("obra_setores", obra_id=obra_id) if obra_id
                        else url_for("obras"))

    # ── DIÁRIOS ──────────────────────────────────────────────────
    @app.route("/diarios")
    @auth.login_required
    @auth.view_required('diario')
    def diarios():
        conn = _conn()
        args = request.args
        items = db.get_diarios(
            conn,
            obra_id=args.get("obra", type=int),
            cliente_id=args.get("cliente", type=int),
            equipe_id=args.get("equipe", type=int),
            status=args.get("status") or None,
            data_ini=args.get("data_ini") or None,
            data_fim=args.get("data_fim") or None,
            pend_abertas=args.get("pend") == "1")
        obras = db.get_obras(conn)
        clientes_ = db.get_clientes(conn)
        equipes_ = db.get_equipes(conn)
        conn.close()
        return render_template("diarios.html", items=items, obras=obras,
                               clientes=clientes_, equipes=equipes_,
                               status_opcoes=DIARIO_STATUS, args=args)

    @app.route("/diarios/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def novo_diario():
        conn = _conn()
        if request.method == "POST":
            try:
                form = request.form.to_dict()
                form["responsavel"] = session.get("nome") or session.get("username", "")
                novo_id = db.create_diario(conn, form, form["responsavel"])
                db.replace_diario_filhos(conn, novo_id, *_form_filhos())
                _audit(conn, f"DIARIO_NOVO #{novo_id}")
                flash("Diário salvo como rascunho. Anexe fotos e envie.", "success")
                conn.close()
                return redirect(url_for("diario_detalhe", id_=novo_id))
            except (ValidationError, ValueError) as e:
                flash(str(e), "error")
                prefill = _form_prefill()
                cat = _catalogos(conn)
                conn.close()
                return render_template("form_diario.html", item=prefill, acao="Novo", **cat)
        cat = _catalogos(conn)
        conn.close()
        return render_template("form_diario.html", item=None, acao="Novo", **cat)

    @app.route("/diarios/<int:id_>")
    @auth.login_required
    @auth.view_required('diario')
    def diario_detalhe(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        if not d:
            return _not_found("Diário não encontrado.", "diarios", conn)
        whatsapp = db.diario_whatsapp_text(d)
        conn.close()
        return render_template("diario_detalhe.html", d=d, whatsapp=whatsapp,
                               categorias_foto=DIARIO_CATEGORIAS_FOTO,
                               max_fotos=DIARIO_MAX_FOTOS)

    @app.route("/diarios/<int:id_>/editar", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def editar_diario(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        if not d:
            return _not_found("Diário não encontrado.", "diarios", conn)
        if request.method == "POST":
            try:
                db.update_diario(conn, id_, request.form.to_dict())
                db.replace_diario_filhos(conn, id_, *_form_filhos())
                flash("Diário atualizado!", "success")
                conn.close()
                return redirect(url_for("diario_detalhe", id_=id_))
            except (ValidationError, ValueError) as e:
                flash(str(e), "error")
        cat = _catalogos(conn)
        conn.close()
        return render_template("form_diario.html", item=d, acao="Editar", **cat)

    @app.route("/diarios/<int:id_>/enviar", methods=["POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def enviar_diario(id_):
        conn = _conn()
        try:
            db.enviar_diario(conn, id_)
            _audit(conn, f"DIARIO_ENVIADO #{id_}")
            flash("Diário enviado para revisão!", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("diario_detalhe", id_=id_))

    @app.route("/diarios/<int:id_>/aprovar", methods=["POST"])
    @auth.admin_required
    def aprovar_diario(id_):
        conn = _conn()
        try:
            db.aprovar_diario(conn, id_, session.get("nome") or session.get("username", ""),
                              request.form.get("obs", ""))
            _audit(conn, f"DIARIO_APROVADO #{id_}")
            flash("Diário aprovado!", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("diario_detalhe", id_=id_))

    @app.route("/diarios/<int:id_>/correcao", methods=["POST"])
    @auth.admin_required
    def correcao_diario(id_):
        conn = _conn()
        try:
            db.pedir_correcao_diario(conn, id_,
                                     session.get("nome") or session.get("username", ""),
                                     request.form.get("obs", ""))
            _audit(conn, f"DIARIO_CORRECAO #{id_}")
            flash("Diário devolvido para correção.", "warning")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("diario_detalhe", id_=id_))

    @app.route("/diarios/<int:id_>/duplicar", methods=["POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def duplicar_diario(id_):
        conn = _conn()
        try:
            novo_id = db.duplicar_diario(conn, id_,
                                         session.get("nome") or session.get("username", ""))
            _audit(conn, f"DIARIO_DUPLICADO #{id_} -> #{novo_id}")
            flash("Diário duplicado — atualize data, serviços, efetivo e fotos.", "success")
            conn.close()
            return redirect(url_for("editar_diario", id_=novo_id))
        except ValidationError as e:
            flash(str(e), "error")
            conn.close()
            return redirect(url_for("diarios"))

    @app.route("/diarios/<int:id_>/excluir", methods=["POST"])
    @auth.admin_required
    def excluir_diario(id_):
        conn = _conn()
        try:
            db.delete_diario(conn, id_, session.get("username", ""))
            _audit(conn, f"DIARIO_EXCLUIDO #{id_}")
            flash("Diário excluído (guardado na lixeira).", "success")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("diarios"))

    # ── FOTOS ────────────────────────────────────────────────────
    @app.route("/diarios/<int:id_>/fotos", methods=["POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def diario_foto_upload(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        if not d:
            return _not_found("Diário não encontrado.", "diarios", conn)
        arquivos = request.files.getlist("fotos")
        categoria = request.form.get("categoria", "Outros")
        legenda = request.form.get("legenda", "")
        salvas, erros = 0, []
        for arq in arquivos:
            if not arq or not arq.filename:
                continue
            ext = os.path.splitext(arq.filename)[1].lower()
            if ext not in _FOTO_EXTS:
                erros.append(f"{arq.filename}: formato não aceito")
                continue
            blob = arq.read()
            if len(blob) > DIARIO_FOTO_MAX_BYTES:
                erros.append(f"{arq.filename}: acima de "
                             f"{DIARIO_FOTO_MAX_BYTES // 1000}KB (comprima)")
                continue
            nome = f"{id_}_{secrets.token_hex(8)}{ext}"
            # Grava o ARQUIVO primeiro; só registra no banco se o disco aceitou.
            # Assim nunca sobra "foto fantasma" (linha sem arquivo). Se o INSERT
            # falhar (limite/estado), apaga o arquivo recém-escrito.
            caminho = os.path.join(_uploads_dir(), nome)
            try:
                with open(caminho, "wb") as fh:
                    fh.write(blob)
            except OSError:
                erros.append(f"{arq.filename}: falha ao salvar no servidor (espaço em disco?)")
                continue
            try:
                db.add_diario_foto(conn, id_, nome, categoria, legenda,
                                   session.get("username", ""),
                                   max_fotos=DIARIO_MAX_FOTOS)
            except ValidationError as e:
                if os.path.exists(caminho):
                    os.remove(caminho)
                erros.append(str(e))
                break
            salvas += 1
        if salvas:
            flash(f"{salvas} foto(s) anexada(s)!", "success")
        for e in erros:
            flash(e, "error")
        conn.close()
        return redirect(url_for("diario_detalhe", id_=id_))

    @app.route("/diarios/foto/<path:nome>")
    @auth.login_required
    @auth.view_required('diario')
    def diario_foto(nome):
        # send_from_directory bloqueia path traversal (nome fica confinado).
        return send_from_directory(_uploads_dir(), nome)

    @app.route("/diarios/foto/<int:foto_id>/excluir", methods=["POST"])
    @auth.login_required
    @auth.perm_required('diario')
    def excluir_diario_foto(foto_id):
        conn = _conn()
        try:
            foto = db.delete_diario_foto(conn, foto_id)
            if foto:
                caminho = os.path.join(_uploads_dir(), foto["arquivo"])
                if os.path.exists(caminho):
                    os.remove(caminho)
                flash("Foto removida.", "success")
                conn.close()
                return redirect(url_for("diario_detalhe", id_=foto["diario_id"]))
            flash("Foto não encontrada.", "warning")
        except ValidationError as e:
            flash(str(e), "error")
        conn.close()
        return redirect(url_for("diarios"))

    # ── SAÍDAS: PDF + PENDÊNCIAS ─────────────────────────────────
    @app.route("/diarios/<int:id_>/pdf")
    @auth.login_required
    @auth.view_required('diario')
    def diario_pdf(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        conn.close()
        if not d:
            flash("Diário não encontrado.", "warning")
            return redirect(url_for("diarios"))
        from pdf_nf import build_diario_pdf
        fotos = [(os.path.join(_uploads_dir(), f["arquivo"]),
                  f["legenda"] or f["categoria"])
                 for f in d["fotos"]
                 if os.path.exists(os.path.join(_uploads_dir(), f["arquivo"]))]
        pdf = build_diario_pdf(d, fotos)
        return _pdf_response(f"diario_{d.get('numero', id_)}.pdf", pdf)

    @app.route("/diarios/pendencias")
    @auth.login_required
    @auth.view_required('diario')
    def diario_pendencias():
        conn = _conn()
        obra_id = request.args.get("obra", type=int)
        items = db.get_pendencias_abertas(conn, obra_id=obra_id)
        obras = db.get_obras(conn)
        conn.close()
        return render_template("diario_pendencias.html", items=items, obras=obras,
                               obra_sel=obra_id)
