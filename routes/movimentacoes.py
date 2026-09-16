"""routes.movimentacoes — CRUD movimentações + documentos de retirada."""
import datetime
import secrets
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _audit, _hoje, _pdf_response, _data_br
from pdf_nf import build_nf_pdf
from constants import EMPRESA
from exceptions import DomainError

# Quantos tokens de formulário já consumidos manter na sessão (anti re-POST).
_MAX_MOV_TOKENS = 20


def register(app):

    @app.route("/movimentacoes")
    @auth.login_required
    @auth.view_required('movimentacoes')
    def movimentacoes():
        conn   = _conn()
        status = request.args.get("status", "")
        # Agrupa por lote: 1 saída = 1 linha na tela (mesmo que tenha N ferramentas)
        lotes  = db.get_lotes(conn, status=status or None)
        docs   = {}
        for d in db.get_documentos_retirada(conn):
            for mid in (d.get("mov_ids") or [d["movimentacao_id"]]):
                docs[mid] = d
        conn.close()
        return render_template("movimentacoes.html", lotes=lotes,
                               filtro_status=status, docs=docs)

    @app.route("/movimentacoes/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def nova_movimentacao():
        conn = _conn()
        try:
            # Privilegiado (admin ou perm_funcionarios) escolhe qualquer responsável.
            # Usuário comum só movimenta no próprio nome (funcionario vinculado).
            is_priv = session.get('role') == 'admin' or \
                (session.get('permissions') or {}).get('funcionarios')
            proprio_id = session.get('funcionario_id')
            if request.method == "POST":
                form_data = request.form.to_dict()
                # Idempotência: token único por carregamento do formulário. Re-POST
                # (refresh/retry/voltar+reenviar) reusa o mesmo token → bloqueado.
                token = form_data.get("form_token", "")
                consumidos = session.get("mov_tokens", [])
                if token and token in consumidos:
                    flash("Esta retirada já foi registrada.", "info")
                    return redirect(url_for("movimentacoes"))
                if not is_priv:
                    if not proprio_id:
                        flash("Seu usuário não está vinculado a um funcionário. Contate o administrador.", "error")
                        return redirect(url_for("movimentacoes"))
                    form_data["responsavel_id"] = str(proprio_id)
                r_id = form_data.get("responsavel_id", "")
                if r_id:
                    try:
                        funcionario = db.get_funcionario(conn, int(r_id))
                        form_data["responsavel_nome"] = funcionario.get("nome", "")
                    except (ValueError, TypeError):
                        pass
                # Multi-ferramentas (linhas de select) com fallback p/ campo singular legado.
                # Filtra linhas vazias e duplicatas (dedupe preserva ordem).
                fer_ids = [f for f in request.form.getlist("ferramenta_ids") if f.strip()]
                fer_ids = list(dict.fromkeys(fer_ids))
                if not fer_ids and form_data.get("ferramenta_id"):
                    fer_ids = [form_data["ferramenta_id"]]
                if not fer_ids:
                    flash("Selecione ao menos uma ferramenta.", "error")
                    return redirect(url_for("nova_movimentacao"))
                # Pré-valida TODAS as ferramentas antes de inserir: existência +
                # disponibilidade (não retirar item Em Uso/Manutenção).
                validos = []  # (id_str, local)
                for fid in fer_ids:
                    try:
                        row = conn.execute("SELECT id, local, status FROM ferramentas WHERE id=?", (int(fid),)).fetchone()
                    except (ValueError, TypeError):
                        row = None
                    if not row:
                        flash("Uma das ferramentas selecionadas não existe mais. Recarregue a página.", "error")
                        return redirect(url_for("nova_movimentacao"))
                    if row["status"] not in ("Disponível", None, ""):
                        flash(f"Ferramenta indisponível (status: {row['status']}). Recarregue a página.", "error")
                        return redirect(url_for("nova_movimentacao"))
                    validos.append((fid, row["local"]))
                # lote_id agrupa todas as ferramentas desta saída numa única
                # movimentação na tela (cada ferramenta segue 1 linha no banco).
                # Loop em transação única: ou todo o lote é gravado, ou nada.
                lote_id = secrets.token_hex(8)
                mov_ids = []
                try:
                    for fid, local in validos:
                        d = dict(form_data)
                        d["ferramenta_id"] = fid
                        d["lote_id"] = lote_id
                        # Origem real de cada ferramenta vem do banco, não do form
                        d["origem"] = local if local else d.get("origem", "")
                        mov_ids.append(db.insert_movimentacao(conn, d, commit=False))
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                emitido_por = session.get('nome', session.get('username', 'Sistema'))
                numero = db.create_documento_retirada(conn, mov_ids, emitido_por)
                # Consome o token só após sucesso (POST falho não queima o token)
                if token:
                    consumidos.append(token)
                    session["mov_tokens"] = consumidos[-_MAX_MOV_TOKENS:]
                flash(f"{len(mov_ids)} movimentação(ões) registrada(s)! Documento {numero} emitido.", "success")
                return redirect(url_for("documento_retirada", mov_id=mov_ids[0]))
            # Só ferramentas disponíveis podem ser retiradas
            ferramentas_list  = db.get_ferramentas(conn, status="Disponível")
            if is_priv:
                funcionarios_list = db.get_funcionarios(conn, status="Ativo")
                proprio_func = None
            else:
                funcionarios_list = []
                proprio_func = db.get_funcionario(conn, proprio_id) if proprio_id else None
            locais = db.locais_disponiveis(conn)
            hoje   = datetime.date.today().isoformat()
            return render_template("form_movimentacao.html",
                                   ferramentas=ferramentas_list,
                                   funcionarios=funcionarios_list,
                                   locais=locais, hoje=hoje,
                                   is_priv=is_priv, proprio_func=proprio_func,
                                   form_token=secrets.token_hex(8))
        finally:
            conn.close()

    @app.route("/movimentacoes/concluir/<int:id_>", methods=["POST"])
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def concluir_movimentacao(id_):
        # Conclusão individual (legado / item avulso). Devolução em lote usa /devolver.
        conn = _conn()
        alterada = db.concluir_movimentacao(conn, id_)
        if alterada:
            flash("Movimentação concluída — ferramenta retornou à origem.", "success")
        else:
            flash("Movimentação inexistente ou já concluída — nada foi alterado.", "warning")
        conn.close()
        return redirect(url_for("movimentacoes"))

    @app.route("/movimentacoes/devolver/<lote_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def devolver_lote(lote_id):
        conn = _conn()
        try:
            lote = db.get_lote(conn, lote_id)
            if not lote:
                flash("Lote não encontrado.", "warning")
                return redirect(url_for("movimentacoes"))
            # Lote já 100% devolvido: não reabre o formulário vazio.
            if lote["status"] != "Ativa":
                flash("Este lote já foi totalmente devolvido.", "info")
                return redirect(url_for("movimentacoes"))
            if request.method == "POST":
                # Conferência item a item: marcadas voltaram; resto fica pendente.
                voltaram = [int(x) for x in request.form.getlist("voltou") if x.isdigit()]
                if not voltaram:
                    flash("Nenhuma ferramenta marcada — nada foi devolvido.", "warning")
                    return redirect(url_for("devolver_lote", lote_id=lote_id))
                devolvidas, restantes = db.devolver_lote(conn, lote_id, voltaram,
                                                         quem=session.get('nome', ''))
                _audit(conn, f"DEVOLVER_LOTE lote={lote_id} devolvidas={devolvidas} restantes={restantes}")
                if restantes:
                    flash(f"{devolvidas} ferramenta(s) devolvida(s). {restantes} ainda em campo (pendente).", "warning")
                else:
                    flash(f"{devolvidas} ferramenta(s) devolvida(s). Lote concluído.", "success")
                return redirect(url_for("movimentacoes"))
            return render_template("devolucao_lote.html", lote=lote)
        finally:
            conn.close()

    @app.route("/movimentacoes/editar/<lote_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.perm_required('movimentacoes')
    def editar_lote(lote_id):
        # Editar = corrigir um lote fresco: incluir ferramenta esquecida ou remover
        # a que entrou por engano — SEM virar devolução (que sujaria o histórico).
        # Adicionar: qualquer usuário com permissão. Remover/corrigir: SÓ admin.
        conn = _conn()
        try:
            lote = db.get_lote(conn, lote_id)
            if not lote:
                flash("Lote não encontrado.", "warning")
                return redirect(url_for("movimentacoes"))
            if lote["status"] != "Ativa":
                flash("Este lote já foi concluído — não há o que editar.", "info")
                return redirect(url_for("movimentacoes"))
            is_admin = session.get('role') == 'admin'
            is_priv  = is_admin or (session.get('permissions') or {}).get('funcionarios')
            # Não-privilegiado só edita movimentação no PRÓPRIO nome (mesma regra
            # da Nova Movimentação) — senão adicionaria ferramenta atribuindo a
            # retirada a outro funcionário (responsável herdado do lote).
            if not is_priv and lote.get("responsavel_id") != session.get("funcionario_id"):
                flash("Você só pode editar movimentações no seu próprio nome.", "error")
                return redirect(url_for("movimentacoes"))
            if request.method == "POST":
                # isdigit() já aqui: id não-numérico adulterado não vira ValueError
                # cru lá no int() do banco (que a rota não pegava → 500).
                adicionar = [f.strip() for f in request.form.getlist("adicionar_ids") if f.strip().isdigit()]
                corrigir  = [int(x) for x in request.form.getlist("corrigir") if x.isdigit()]
                if corrigir and not is_admin:
                    flash("Apenas o administrador pode remover/corrigir ferramentas do lote.", "error")
                    return redirect(url_for("editar_lote", lote_id=lote_id))
                if not adicionar and not corrigir:
                    flash("Nada foi alterado.", "info")
                    return redirect(url_for("movimentacoes"))
                try:
                    add, corr = db.editar_lote(conn, lote_id, adicionar=adicionar,
                                               corrigir=corrigir, quem=session.get('nome', ''))
                # DomainError cobre ValidationError/NotFound/FerramentaNotFound;
                # ValueError é defesa extra. Antes só pegava ValidationError, então
                # ferramenta apagada entre load e POST caía em 500 e descartava
                # as correções em silêncio.
                except (DomainError, ValueError) as e:
                    flash(str(e) or "Não foi possível editar o lote.", "error")
                    return redirect(url_for("editar_lote", lote_id=lote_id))
                _audit(conn, f"EDITAR_LOTE lote={lote_id} add={add} corrigidas={corr} "
                             f"por={session.get('username','?')}")
                partes = []
                if add:  partes.append(f"{add} adicionada(s)")
                if corr: partes.append(f"{corr} corrigida(s)")
                flash("Lote atualizado: " + " e ".join(partes) + ".", "success")
                return redirect(url_for("movimentacoes"))
            disponiveis = db.get_ferramentas(conn, status="Disponível")
            return render_template("editar_lote.html", lote=lote,
                                   disponiveis=disponiveis, is_admin=is_admin)
        finally:
            conn.close()


    @app.route("/documento/retirada/<int:mov_id>")
    @auth.login_required
    @auth.perm_required('relatorios')
    def documento_retirada(mov_id):
        conn = _conn()
        doc  = db.get_documento_retirada(conn, mov_id)
        mov  = conn.execute("SELECT * FROM movimentacoes WHERE id=?", (mov_id,)).fetchone()
        conn.close()
        if not doc:
            flash("Documento não encontrado.", "warning")
            return redirect(url_for("movimentacoes"))
        return render_template("documento_retirada.html", doc=doc,
                               mov=dict(mov) if mov else {}, empresa=EMPRESA)

    @app.route("/documento/retirada/<int:mov_id>/pdf")
    @auth.login_required
    @auth.perm_required('relatorios')
    def documento_retirada_pdf(mov_id):
        conn = _conn()
        doc = db.get_documento_retirada(conn, mov_id)
        conn.close()
        if not doc:
            flash("Documento não encontrado.", "warning")
            return redirect(url_for("movimentacoes"))
        itens = doc.get("itens") or []
        if itens:
            linhas = [(it.get("label", ""), it.get("origem", "")) for it in itens]
        else:
            linhas = [(doc.get("ferramenta_label", ""), doc.get("origem", ""))]
        rodape_partes = []
        if doc.get("motivo"):
            rodape_partes.append(f"Motivo: {doc['motivo']}")
        if doc.get("data_retorno_prev"):
            rodape_partes.append(f"Retorno previsto: {_data_br(doc['data_retorno_prev'])}")
        pdf = build_nf_pdf(
            titulo="Comprovante de Retirada",
            numero=doc.get("numero", mov_id),
            data=_data_br(doc.get("data")) or _hoje(),
            dest_titulo="RESPONSÁVEL",
            dest_linhas=[doc.get("responsavel", ""),
                         (f"Destino: {doc.get('destino')}" if doc.get("destino") else "")],
            colunas=["Ferramenta", "Origem"],
            linhas=linhas,
            col_widths_mm=[120, 60],
            rodape=" • ".join(rodape_partes) or None,
            assinaturas=["Responsável", "Entregue por"],
        )
        return _pdf_response(f"comprovante_retirada_{doc.get('numero', mov_id)}.pdf", pdf)

    @app.route("/documentos")
    @auth.login_required
    @auth.perm_required('relatorios')
    def documentos():
        conn = _conn()
        docs = db.get_documentos_retirada(conn)
        conn.close()
        return render_template("documentos.html", docs=docs)
