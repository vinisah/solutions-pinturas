"""routes.kits — Locação de kits: retirar, movimentações, devolução, aprovação.

Kits são criados/excluídos em Central de Cadastros (admin). Aqui só operação:
retirar (saída), listar movimentações, devolver (com tolerância) e aprovar.
"""
import datetime
import secrets
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _audit, _hoje, _pdf_response, _safe_float, _safe_int
from pdf_nf import build_nf_pdf

# Tokens de formulário já consumidos a manter na sessão (anti re-POST de retirada).
_MAX_KIT_TOKENS = 20


def register(app):

    @app.route("/kits")
    @auth.login_required
    @auth.view_required('kits')
    def kits():
        # Tela inicial: 2 funções (Retirar Kits / Movimentações de Kits)
        conn = _conn()
        total_kits = len(db.get_kits(conn))
        em_campo   = len(db.get_kit_retiradas(conn, status="Em Campo"))
        pendentes  = len(db.get_kit_retiradas(conn, status="Aguardando Aprovação"))
        conn.close()
        return render_template("kits.html", total_kits=total_kits,
                               em_campo=em_campo, pendentes=pendentes)

    # ── Retirar kit (saída / locação) ─────────────────────────────
    @app.route("/kits/retirar", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('kits')
    def kit_retirar():
        conn = _conn()
        is_priv = session.get('role') == 'admin' or \
            (session.get('permissions') or {}).get('funcionarios')
        proprio_id = session.get('funcionario_id')
        retirado_por = session.get('nome', session.get('username', 'Sistema'))

        if request.method == "POST":
            # Idempotência: token único por carregamento do form. Re-POST (F5 / voltar
            # + reenviar) reusa o mesmo token → bloqueado, evita débito duplicado.
            token = request.form.get("form_token", "")
            consumidos = session.get("kit_tokens", [])
            if token and token in consumidos:
                flash("Esta retirada já foi registrada.", "info")
                conn.close()
                return redirect(url_for("kit_movimentacoes"))
            kit_ids = request.form.getlist("kit_ids")
            if not kit_ids:
                flash("Selecione ao menos um kit para retirar.", "error")
                conn.close()
                return redirect(url_for("kit_retirar"))
            # SEC-11: teto no nº de kits por POST. O clamp 1..100 por kit (abaixo)
            # não limita quantos kits o form manda — sem isto, milhares de kit_ids
            # × 100 trava o worker. 50 × 100 = 5.000 transações no pior caso.
            if len(kit_ids) > 50:
                flash("Selecione no máximo 50 kits por vez.", "error")
                conn.close()
                return redirect(url_for("kit_retirar"))

            # Responsável: usuário comum só retira no próprio nome
            if is_priv:
                resp_id = request.form.get("responsavel_id", "")
            else:
                if not proprio_id:
                    conn.close()
                    flash("Seu usuário não está vinculado a um funcionário. Contate o administrador.", "error")
                    return redirect(url_for("kits"))
                resp_id = str(proprio_id)
            if not resp_id:
                flash("Selecione o responsável.", "error")
                conn.close()
                return redirect(url_for("kit_retirar"))

            try:
                func = db.get_funcionario(conn, int(resp_id))
            except (ValueError, TypeError):
                func = {}
            resp_nome = func.get("nome", "")

            # Centro de custo: retirada de kit vai obrigatoriamente para uma obra.
            obra_id = request.form.get("obra_id") or None
            if not db._obra_id_valida(conn, obra_id):
                flash("Selecione a obra (centro de custo) da retirada.", "error")
                conn.close()
                return redirect(url_for("kit_retirar"))

            total_faltou = []
            total_retiradas = 0
            qtds_log = {}
            for kid in kit_ids:
                try:
                    kid_int = int(kid)
                except (ValueError, TypeError):
                    continue
                # Quantidade de unidades deste kit: clamp 1..100 (SEC-11: evita
                # loop sem teto que trava o worker / zera estoque com qtd absurda).
                qtd = max(1, min(100, _safe_int(request.form.get(f"qtd_{kid}"), 1)))
                qtds_log[kid] = qtd
                faltou_kit = []
                for _ in range(qtd):
                    try:
                        _rid, faltou = db.retirar_kit(conn, kid_int, int(resp_id),
                                                      resp_nome, retirado_por, obra_id=int(obra_id))
                        total_retiradas += 1
                        if faltou and not faltou_kit:
                            faltou_kit = faltou  # registra faltas só 1× por kit
                    except (ValueError, TypeError):
                        continue
                if faltou_kit:
                    kit = db.get_kit(conn, kid_int)
                    for f in faltou_kit:
                        total_faltou.append(f"{kit.get('nome','Kit')}: {f['item_nome']}")
            if token and total_retiradas:
                consumidos.append(token)
                session["kit_tokens"] = consumidos[-_MAX_KIT_TOKENS:]
            _audit(conn, f"KIT_RETIRAR kits={kit_ids} qtds={qtds_log} total={total_retiradas} resp={resp_nome}")
            conn.close()
            if total_retiradas == 0:
                flash("Nenhuma retirada foi registrada — o kit pode ter sido excluído ou está sem itens. "
                      "Nada saiu do estoque.", "warning")
            elif total_faltou:
                flash(f"{total_retiradas} retirada(s) registrada(s). Itens em falta no estoque (não saíram): "
                      + "; ".join(total_faltou), "warning")
            else:
                flash(f"{total_retiradas} retirada(s) registrada(s) com sucesso!", "success")
            return redirect(url_for("kit_movimentacoes"))

        kits_list = db.get_kits(conn)
        if is_priv:
            funcionarios_list = db.get_funcionarios(conn, status="Ativo")
            proprio_func = None
        else:
            funcionarios_list = []
            proprio_func = db.get_funcionario(conn, proprio_id) if proprio_id else None
        obras_list = db.get_obras(conn)
        hoje = datetime.date.today().isoformat()
        conn.close()
        return render_template("kit_retirar.html", kits=kits_list,
                               funcionarios=funcionarios_list, hoje=hoje,
                               is_priv=is_priv, proprio_func=proprio_func,
                               obras=obras_list, form_token=secrets.token_hex(8))

    # ── Movimentações de kits (lista de retiradas) ────────────────
    @app.route("/kits/movimentacoes")
    @auth.login_required
    @auth.view_required('kits')
    def kit_movimentacoes():
        conn = _conn()
        retiradas = db.get_kit_retiradas(conn)
        conn.close()
        return render_template("kit_movimentacoes.html", retiradas=retiradas)

    # ── Devolução (com tolerância: faltou/quebrou/perdeu) ─────────
    @app.route("/kits/devolver/<int:retirada_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('kits')
    def kit_devolver(retirada_id):
        conn = _conn()
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada:
            conn.close()
            flash("Retirada não encontrada.", "warning")
            return redirect(url_for("kit_movimentacoes"))
        # IDOR: usuário comum (não admin, sem perm 'funcionarios') só devolve a
        # PRÓPRIA retirada — não pode fechar a devolução de um colega por id.
        is_priv = session.get('role') == 'admin' or \
            (session.get('permissions') or {}).get('funcionarios')
        if not is_priv and str(retirada.get('responsavel_id')) != str(session.get('funcionario_id')):
            conn.close()
            flash("Você só pode devolver retiradas no seu próprio nome.", "error")
            return redirect(url_for("kit_movimentacoes"))
        if retirada["status"] == "Devolvido":
            conn.close()
            flash("Esta retirada já foi devolvida.", "info")
            return redirect(url_for("kit_movimentacoes"))
        # Devolução direta só vale para retirada 'Em Campo'. Se já está pendente,
        # o caminho é a aprovação (evita ValidationError confuso no POST direto).
        if retirada["status"] == "Aguardando Aprovação":
            conn.close()
            flash("Esta devolução já foi enviada e aguarda aprovação.", "info")
            return redirect(url_for("kit_movimentacoes"))
        # Agrupa por item_id: 1 campo por item de estoque na tela e no POST
        # (kit com mesmo item em 2 linhas devolvia só metade).
        retirada["itens"] = db._agrupa_itens_por_id(retirada["itens"])

        is_admin = session.get('role') == 'admin'
        if request.method == "POST":
            devolucao = []
            for it in retirada["itens"]:
                iid = it.get("item_id")
                qtd_saiu = _safe_float(it.get("quantidade")) or 0
                ok  = _safe_float(request.form.get(f"ok_{iid}", 0))
                fal = _safe_float(request.form.get(f"faltou_{iid}", 0))
                qbr = _safe_float(request.form.get(f"quebrou_{iid}", 0))
                per = _safe_float(request.form.get(f"perdeu_{iid}", 0))
                obs = request.form.get(f"obs_{iid}", "").strip()
                devolucao.append({
                    "item_id": iid, "item_nome": it.get("item_nome", ""),
                    "qtd_saiu": qtd_saiu, "qtd_ok": ok, "qtd_faltou": fal,
                    "qtd_quebrou": qbr, "qtd_perdeu": per, "obs": obs,
                })
            quem = session.get('nome', session.get('username', 'Sistema'))
            status = db.registrar_devolucao_kit(
                conn, retirada_id, devolucao, quem,
                aprovado=is_admin, aprovado_por=quem if is_admin else None
            )
            _audit(conn, f"KIT_DEVOLUCAO retirada={retirada_id} status={status}")
            conn.close()
            if status == "Devolvido":
                flash("Devolução registrada. Itens em bom estado retornaram ao estoque (Usados).", "success")
            else:
                flash("Devolução enviada para aprovação do administrador.", "info")
            return redirect(url_for("kit_movimentacoes"))

        conn.close()
        return render_template("kit_devolucao.html", retirada=retirada,
                               is_admin=is_admin, aprovacao=False)

    # ── Aprovar devolução pendente (admin) ────────────────────────
    @app.route("/kits/aprovar/<int:retirada_id>", methods=["GET", "POST"])
    @auth.admin_required
    def kit_aprovar(retirada_id):
        conn = _conn()
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada or retirada["status"] != "Aguardando Aprovação":
            conn.close()
            flash("Retirada não está aguardando aprovação.", "warning")
            return redirect(url_for("kit_movimentacoes"))
        retirada["itens"] = db._agrupa_itens_por_id(retirada["itens"])  # 1 linha por item de estoque
        if request.method == "POST":
            quem = session.get('nome', session.get('username', 'Admin'))
            db.aprovar_devolucao_kit(conn, retirada_id, quem)
            _audit(conn, f"KIT_APROVAR_DEVOLUCAO retirada={retirada_id}")
            conn.close()
            flash("Devolução aprovada. Itens retornaram ao estoque (Usados).", "success")
            return redirect(url_for("kit_movimentacoes"))
        conn.close()
        # Reusa tela de devolução em modo leitura/aprovação
        return render_template("kit_devolucao.html", retirada=retirada,
                               is_admin=True, aprovacao=True)

    # ── Relatório de kit (comprovante antigo, compat) ─────────────
    @app.route("/relatorio/kit/<int:rel_id>")
    @auth.login_required
    @auth.perm_required('relatorios')
    def relatorio_kit(rel_id):
        conn = _conn()
        rel = db.get_relatorio_kit(conn, rel_id)
        conn.close()
        if not rel:
            flash("Relatório não encontrado.", "warning")
            return redirect(url_for("kits"))
        return render_template("relatorio_kit.html", rel=rel)

    @app.route("/relatorio/kit/<int:rel_id>/pdf")
    @auth.login_required
    @auth.perm_required('relatorios')
    def relatorio_kit_pdf(rel_id):
        conn = _conn()
        rel = db.get_relatorio_kit(conn, rel_id)
        conn.close()
        if not rel:
            flash("Relatório não encontrado.", "warning")
            return redirect(url_for("kits"))
        itens = rel.get("itens") or []
        linhas = [
            (it.get("item_nome") or it.get("label") or it.get("nome") or "",
             f"{_safe_float(it.get('quantidade') or it.get('qtd')):g}")
            for it in itens
        ]
        dest = [f"Kit: {rel.get('kit_nome', '')}" + (f" ({rel.get('kit_codigo')})" if rel.get('kit_codigo') else "")]
        if rel.get("obra"):
            dest.append(f"Obra: {rel['obra']}")
        if rel.get("responsavel"):
            dest.append(f"Responsável: {rel['responsavel']}")
        pdf = build_nf_pdf(
            titulo="Comprovante de Kit",
            numero=rel.get("id", rel_id),
            data=rel.get("data_saida") or _hoje(),
            dest_titulo="KIT / RESPONSÁVEL",
            dest_linhas=dest,
            colunas=["Item", "Qtd"],
            linhas=linhas,
            col_widths_mm=[140, 40],
            assinaturas=["Responsável", "Entregue por"],
        )
        return _pdf_response(f"comprovante_kit_{rel_id}.pdf", pdf)
