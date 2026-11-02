"""routes.kits. Locação de kits: retirar, movimentações, devolução, aprovação.

Kits são criados/excluídos em Central de Cadastros (admin). Aqui só operação:
retirar (saída), listar movimentações, devolver (com tolerância) e aprovar.
"""
from brasil import agora_br, hoje_br
import datetime
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _audit, _hoje, _pdf_response, _safe_float, _safe_int
from pdf_nf import build_nf_pdf
from exceptions import ValidationError
from services.relatorios import detalhar_kit


def _itens_informados(retirada):
    result = []
    for item in db._agrupa_itens_por_id(retirada['itens']):
        ref = item.get('item_ref', item.get('item_id'))
        if any(request.form.get(f'{key}_{ref}', '').strip() == ''
               for key in ('ok', 'faltou', 'quebrou', 'perdeu')):
            raise ValidationError('Preencha todas as quantidades da correção, inclusive os zeros.')
        result.append({'item_id': item.get('item_id'), 'item_ref': ref,
                       **{f'qtd_{key}': request.form.get(f'{key}_{ref}', '')
                          for key in ('ok', 'faltou', 'quebrou', 'perdeu')},
                       'obs': request.form.get(f'obs_{ref}', '').strip()})
    return result



def register(app):

    @app.route("/kits")
    @auth.login_required
    @auth.permission_required('kits.ver')
    def kits():
        conn = _conn()
        catalogo = db.get_kits(conn)
        total_kits = len(catalogo)
        em_campo   = len(db.get_kit_retiradas(conn, status="Em Campo"))
        pendentes  = len(db.get_kit_retiradas(conn, status="Aguardando Aprovação"))
        conn.close()
        return render_template("kits.html", total_kits=total_kits, catalogo=catalogo,
                               em_campo=em_campo, pendentes=pendentes)

    # ── Retirar kit (saída / locação) ─────────────────────────────
    @app.route("/kits/retirar", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('kits.operar')
    def kit_retirar():
        conn = _conn()
        is_priv = auth.can('kits.terceiros')
        proprio_id = session.get('funcionario_id')
        retirado_por = session.get('nome', session.get('username', 'Sistema'))

        if request.method == "POST":
            from services.kits import retirar_lote
            from formularios import validar_operacao
            try:
                resp_id = request.form.get('responsavel_id') if is_priv else proprio_id
                selection = [(kid, request.form.get(f'qtd_{kid}', '1'))
                             for kid in request.form.getlist('kit_ids')]
                result = retirar_lote(conn, selection, resp_id, request.form.get('obra_id'),
                                      retirado_por, validar_operacao(),
                                      permitir_faltas=request.form.get('permitir_faltas') == '1')
            except ValidationError as exc:
                flash(f'{exc} Nenhuma nova retirada deste envio foi gravada.', 'error')
            else:
                _audit(conn, f"KIT_RETIRAR retiradas={result['retiradas']} resp={resp_id}")
                conn.close()
                total = len(result['retiradas'])
                if result['faltas']:
                    flash(f"{total} retirada(s) registrada(s) com faltas: " +
                          '; '.join(f['item_nome'] for f in result['faltas']), 'warning')
                else:
                    flash(f"{total} retirada(s) registrada(s) com sucesso!", 'success')
                return redirect(url_for('kit_movimentacoes'))

        kits_list = db.get_kits(conn)
        if is_priv:
            funcionarios_list = db.get_funcionarios(conn, status="Ativo")
            proprio_func = None
        else:
            funcionarios_list = []
            proprio_func = db.get_funcionario(conn, proprio_id) if proprio_id else None
        obras_list = db.get_obras(conn)
        hoje = hoje_br().isoformat()
        conn.close()
        return render_template("kit_retirar.html", kits=kits_list,
                               funcionarios=funcionarios_list, hoje=hoje,
                               is_priv=is_priv, proprio_func=proprio_func,
                               obras=obras_list)

    # ── Movimentações de kits (lista de retiradas) ────────────────
    @app.route("/kits/movimentacoes")
    @auth.login_required
    @auth.permission_required('kits.ver')
    def kit_movimentacoes():
        conn = _conn()
        retiradas = db.get_kit_retiradas(conn)
        conn.close()
        return render_template("kit_movimentacoes.html", retiradas=retiradas)

    @app.route('/kits/retiradas/<int:retirada_id>')
    @auth.login_required
    @auth.permission_required('kits.ver')
    def kit_detalhe(retirada_id):
        import json
        conn = _conn()
        try:
            retirada = db.get_kit_retirada(conn, retirada_id)
            if not retirada:
                flash('Retirada não encontrada.', 'error')
                return redirect(url_for('kit_movimentacoes'))
            historico = [dict(r) for r in conn.execute(
                'SELECT * FROM kit_historico WHERE retirada_id=? ORDER BY id DESC', (retirada_id,))]
            for evento in historico:
                evento['antes'] = json.loads(evento['antes_json'])
                evento['depois'] = json.loads(evento['depois_json'])
            movimentos = [dict(r) for r in conn.execute(
                'SELECT * FROM estoque_movimentos WHERE kit_retirada_id=? ORDER BY id', (retirada_id,))]
            return render_template('kit_detalhe.html', retirada=retirada, historico=historico, movimentos=movimentos)
        finally:
            conn.close()

    @app.route('/kits/corrigir/<int:retirada_id>', methods=['GET', 'POST'])
    @auth.permission_required('kits.corrigir')
    def kit_corrigir(retirada_id):
        from services.kits import corrigir, conferir_devolucao
        from formularios import validar_operacao
        conn = _conn()
        try:
            retirada = db.get_kit_retirada(conn, retirada_id)
            if retirada and not auth.pode_operar('kits', retirada.get('responsavel_id')):
                return auth.acesso_negado()
            if not retirada or retirada['status'] != 'Aguardando Aprovação':
                flash('Somente devoluções pendentes podem ser corrigidas.', 'error')
                return redirect(url_for('kit_movimentacoes'))
            if request.method == 'POST':
                try:
                    corrigir(conn, retirada_id, _itens_informados(retirada),
                             session.get('nome', 'Admin'), request.form.get('justificativa'),
                             request.form.get('versao'), validar_operacao())
                except ValidationError as exc:
                    flash(str(exc), 'error')
                else:
                    flash('Correção registrada no histórico. Confira os valores antes de aprovar.', 'success')
                    return redirect(url_for('kit_aprovar', retirada_id=retirada_id) if auth.can('kits.aprovar')
                                    else url_for('kit_movimentacoes'))
            try:
                retirada['devolucao'] = conferir_devolucao(retirada, retirada['devolucao'])
            except ValidationError:
                flash('O registro anterior está incompleto. Confira todas as linhas; ele será preservado no histórico.', 'warning')
                retirada['devolucao'] = []
            retirada['itens'] = db._agrupa_itens_por_id(retirada['itens'])
            return render_template('kit_devolucao.html', retirada=retirada,
                                   is_admin=True, aprovacao=False, correcao=True)
        finally:
            conn.close()

    # ── Devolução (com tolerância: faltou/quebrou/perdeu) ─────────
    @app.route("/kits/devolver/<int:retirada_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('kits.operar')
    def kit_devolver(retirada_id):
        conn = _conn()
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada:
            conn.close()
            flash("Retirada não encontrada.", "warning")
            return redirect(url_for("kit_movimentacoes"))
        # IDOR: usuário comum (não admin, sem perm 'funcionarios') só devolve a
        # PRÓPRIA retirada. não pode fechar a devolução de um colega por id.
        is_priv = auth.can('kits.terceiros')
        if not auth.pode_operar('kits', retirada.get('responsavel_id')):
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

        is_admin = auth.can('kits.aprovar')
        if request.method == "POST":
            devolucao = []
            for it in retirada["itens"]:
                iid = it.get("item_ref", it.get("item_id"))
                qtd_saiu = _safe_float(it.get("quantidade")) or 0
                ok  = request.form.get(f"ok_{iid}", 0)
                fal = request.form.get(f"faltou_{iid}", 0)
                qbr = request.form.get(f"quebrou_{iid}", 0)
                per = request.form.get(f"perdeu_{iid}", 0)
                obs = request.form.get(f"obs_{iid}", "").strip()
                devolucao.append({
                    "item_id": it.get("item_id"), "item_ref": iid, "item_nome": it.get("item_nome", ""),
                    "qtd_saiu": qtd_saiu, "qtd_ok": ok, "qtd_faltou": fal,
                    "qtd_quebrou": qbr, "qtd_perdeu": per, "obs": obs,
                })
            quem = session.get('nome', session.get('username', 'Sistema'))
            try:
                status = db.registrar_devolucao_kit(
                    conn, retirada_id, devolucao, quem,
                    aprovado=is_admin, aprovado_por=quem if is_admin else None
                )
            except ValidationError as exc:
                conn.close()
                flash(str(exc), 'error')
                return render_template('kit_devolucao.html', retirada=retirada,
                                       is_admin=is_admin, aprovacao=False)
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
    @auth.permission_required('kits.aprovar')
    def kit_aprovar(retirada_id):
        conn = _conn()
        retirada = db.get_kit_retirada(conn, retirada_id)
        if not retirada or retirada["status"] != "Aguardando Aprovação":
            conn.close()
            flash("Retirada não está aguardando aprovação.", "warning")
            return redirect(url_for("kit_movimentacoes"))
        retirada["itens"] = db._agrupa_itens_por_id(retirada["itens"])  # 1 linha por item de estoque
        erro_conferencia = None
        try:
            retirada['devolucao'] = db._sanitiza_devolucao_kit(retirada, retirada.get('devolucao', []))
        except ValidationError as exc:
            erro_conferencia = str(exc)
        if request.method == "POST":
            quem = session.get('nome', session.get('username', 'Admin'))
            try:
                db.aprovar_devolucao_kit(conn, retirada_id, quem, versao=request.form.get('versao', ''))
            except ValidationError as exc:
                conn.close()
                flash(str(exc), 'error')
                return redirect(url_for('kit_aprovar', retirada_id=retirada_id))
            _audit(conn, f"KIT_APROVAR_DEVOLUCAO retirada={retirada_id}")
            conn.close()
            flash("Devolução aprovada. Itens retornaram ao estoque (Usados).", "success")
            return redirect(url_for("kit_movimentacoes"))
        conn.close()
        # Reusa tela de devolução em modo leitura/aprovação
        return render_template("kit_devolucao.html", retirada=retirada,
                               is_admin=True, aprovacao=True, erro_conferencia=erro_conferencia)

    # ── Relatório de kit (comprovante antigo, compat) ─────────────
    @app.route("/relatorio/kit/<int:rel_id>")
    @auth.login_required
    @auth.permission_required('relatorios.ver')
    def relatorio_kit(rel_id):
        conn = _conn()
        try:
            rel = db.get_relatorio_kit(conn, rel_id)
        finally:
            conn.close()
        if not rel:
            flash("Relatório não encontrado.", "warning")
            return redirect(url_for("relatorios"))
        return render_template("relatorio_kit.html", rel=detalhar_kit(rel))

    @app.route("/relatorio/kit/<int:rel_id>/pdf")
    @auth.login_required
    @auth.permission_required('relatorios.ver')
    def relatorio_kit_pdf(rel_id):
        conn = _conn()
        try:
            rel = db.get_relatorio_kit(conn, rel_id)
        finally:
            conn.close()
        if not rel:
            flash("Relatório não encontrado.", "warning")
            return redirect(url_for("relatorios"))
        rel = detalhar_kit(rel)
        itens = rel['itens']
        linhas = [
            (it['nome_texto'], it['quantidade_texto'])
            for it in itens
        ]
        if not linhas:
            linhas = [('Itens a conferir' if rel['itens_a_conferir'] else 'Nenhum item registrado', '')]
        dest = [f"Kit: {rel.get('kit_nome', '')}" + (f" ({rel.get('kit_codigo')})" if rel.get('kit_codigo') else "")]
        if rel.get("obra"):
            dest.append(f"Obra: {rel['obra']}")
        if rel.get("responsavel"):
            dest.append(f"Responsável: {rel['responsavel']}")
        pdf = build_nf_pdf(
            titulo="Comprovante de Kit",
            numero=rel.get("id", rel_id),
            data=rel['data_saida_texto'],
            dest_titulo="KIT / RESPONSÁVEL",
            dest_linhas=dest,
            colunas=["Item", "Qtd"],
            linhas=linhas,
            col_widths_mm=[140, 40],
            rodape=rel['nota'],
            assinaturas=["Responsável", "Entregue por"],
        )
        return _pdf_response(f"comprovante_kit_{rel_id}.pdf", pdf)
