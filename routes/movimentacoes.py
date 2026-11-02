"""routes.movimentacoes. CRUD movimentações + documentos de retirada."""
from brasil import agora_br, hoje_br
import datetime
import secrets
from flask import render_template, request, redirect, url_for, flash, session, abort

import database as db
import auth
from helpers import _conn, _audit, _hoje, _pdf_response, _data_br
from pdf_nf import build_nf_pdf
from constants import EMPRESA
from exceptions import DomainError
from services.movimentacoes import retirar_lote, versao_lote, consultar_eventos
from formularios import validar_operacao



def _filtrar_lotes_por_ferramenta(lotes, filtro, status):
    from services.consulta_movimentacoes import corresponde as buscar
    if not filtro.strip():
        return lotes

    def corresponde(item):
        return item['status'] == status and buscar(item['ferramenta_desc'], filtro)

    # Mantém o lote completo para preservar documentos, ações e contagens.
    encontrados = []
    for lote in lotes:
        for item in lote['itens']:
            item['encontrada_na_busca'] = corresponde(item)
        if any(i['encontrada_na_busca'] for i in lote['itens']):
            encontrados.append(lote)
    return encontrados


def register(app):

    def revisao_solicitada():
        valor = request.args.get('revisao')
        if valor is None:
            return None
        if not valor.isascii() or not valor.isdecimal() or len(valor) > 9 or int(valor) < 1:
            abort(400)
        return int(valor)

    @app.route("/movimentacoes")
    @auth.login_required
    @auth.permission_required('movimentacoes.ver')
    def movimentacoes():
        status = request.args.get("status", "Ativa")
        if status not in ("Ativa", "Concluída", "A conferir"):
            status = "Ativa"
        filtro = request.args.get("filtro", "").strip()
        antes = request.args.get('antes')
        if antes is not None:
            if not antes.isascii() or not antes.isdecimal() or len(antes)>19 or not 0<int(antes)<=9223372036854775807:
                abort(400)
            antes = int(antes)
        from services.consulta_movimentacoes import listar
        conn = _conn()
        try:
            lotes, ferramentas_busca, proximo = listar(conn, status, filtro, antes)
            docs = db.movimentos_com_documento(conn,
                [mid for lote in lotes for mid in lote['mov_ids']])
        finally:
            conn.close()
        return render_template("movimentacoes.html", lotes=lotes,
                               filtro_status=status, filtro=filtro, antes=antes, proximo=proximo,
                               ferramentas_busca=ferramentas_busca, docs=docs)

    @app.route("/movimentacoes/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('movimentacoes.operar')
    def nova_movimentacao():
        conn = _conn()
        try:
            # Privilegiado (admin ou perm_funcionarios) escolhe qualquer responsável.
            # Usuário comum só movimenta no próprio nome (funcionario vinculado).
            is_priv = auth.can('movimentacoes.terceiros')
            proprio_id = session.get('funcionario_id')
            if request.method == "POST":
                form_data = request.form.to_dict()
                if not is_priv:
                    if not proprio_id:
                        flash("Seu usuário não está vinculado a um funcionário. Contate o administrador.", "error")
                        return redirect(url_for("movimentacoes"))
                    form_data["responsavel_id"] = str(proprio_id)
                fer_ids = [f.strip() for f in request.form.getlist('ferramenta_ids') if f.strip()]
                if not fer_ids and form_data.get('ferramenta_id'):
                    fer_ids = [form_data['ferramenta_id']]
                emitido_por = session.get('nome', session.get('username', 'Sistema'))
                try:
                    chave = validar_operacao()
                    mov_ids, numero = retirar_lote(conn, fer_ids, form_data, emitido_por, chave=chave)
                except db.ValidationError as e:
                    flash(str(e), 'error')
                else:
                    flash(f"Retirada registrada: {len(mov_ids)} ferramenta(s). Comprovante {numero}.", "success")
                    return redirect(url_for('documento_retirada', mov_id=mov_ids[0]))
            # Só ferramentas disponíveis podem ser retiradas
            selecionadas = request.form.getlist('ferramenta_ids') or ([request.form['ferramenta_id']] if request.form.get('ferramenta_id') else [''])
            ferramentas_list = [f for f in db.get_ferramentas(conn)
                                if f['status'] == 'Disponível' or str(f['id']) in selecionadas]
            if is_priv:
                funcionarios_list = db.get_funcionarios(conn, status="Ativo")
                proprio_func = None
            else:
                funcionarios_list = []
                proprio_func = db.get_funcionario(conn, proprio_id) if proprio_id else None
            locais = db.locais_disponiveis(conn)
            if request.form.get('destino') and request.form['destino'] not in locais:
                locais.append(request.form['destino'])
            hoje   = hoje_br().isoformat()
            return render_template("form_movimentacao.html",
                                   ferramentas=ferramentas_list,
                                   funcionarios=funcionarios_list,
                                   locais=locais, hoje=hoje,
                                   is_priv=is_priv, proprio_func=proprio_func,
                                   selecionadas=selecionadas)
        finally:
            conn.close()

    @app.route('/movimentacoes/historico')
    @auth.login_required
    @auth.permission_required('movimentacoes.ver')
    def historico_movimentacoes():
        antes = request.args.get('antes')
        if antes is not None:
            if not antes.isascii() or not antes.isdecimal() or len(antes) > 19 or not 0 < int(antes) <= 9223372036854775807:
                abort(400)
            antes = int(antes)
        lote_id = request.args.get('lote', '')
        if len(lote_id) > 100:
            abort(400)
        conn = _conn()
        try:
            eventos, tem_mais = consultar_eventos(conn, lote_id=lote_id, antes=antes)
            return render_template('historico_movimentacoes.html', eventos=eventos,
                tem_mais=tem_mais, lote_id=lote_id, antes=antes)
        finally:
            conn.close()

    @app.route("/movimentacoes/concluir/<int:id_>", methods=["POST"])
    @auth.login_required
    @auth.permission_required('movimentacoes.operar')
    def concluir_movimentacao(id_):
        # Formulários antigos encaminham à conferência atual, sem alterar estoque.
        conn = _conn()
        try:
            mov = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (id_,)).fetchone()
        finally:
            conn.close()
        if mov and mov['status'] == 'Ativa':
            flash('Confira as ferramentas recebidas antes de confirmar a devolução.', 'info')
            return redirect(url_for('devolver_lote', lote_id=db._lote_key(dict(mov))))
        flash("Movimentação inexistente ou já encerrada. nada foi alterado.", "warning")
        return redirect(url_for("movimentacoes"))

    @app.route("/movimentacoes/devolver/<lote_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('movimentacoes.operar')
    def devolver_lote(lote_id):
        conn = _conn()
        try:
            lote = db.get_lote(conn, lote_id)
            if not lote:
                flash("Lote não encontrado.", "warning")
                return redirect(url_for("movimentacoes"))
            if not auth.pode_operar('movimentacoes', lote.get('responsavel_id')):
                return auth.acesso_negado('Você só pode devolver ferramentas no seu próprio nome.')
            # Lote já 100% devolvido: não reabre o formulário vazio.
            if lote["status"] == "Concluída":
                flash("Este lote já foi totalmente devolvido.", "info")
                return redirect(url_for("movimentacoes"))
            if request.method == "POST":
                # Conferência item a item: marcadas voltaram; resto fica pendente.
                voltaram = request.form.getlist("voltou")
                if not voltaram:
                    flash("Nenhuma ferramenta marcada. nada foi devolvido.", "warning")
                    return redirect(url_for("devolver_lote", lote_id=lote_id))
                try:
                    chave = validar_operacao()
                    devolvidas, restantes = db.devolver_lote(conn, lote_id, voltaram,
                        quem=session.get('nome', ''), versao=request.form.get('versao', ''), chave=chave,
                        funcionario_permitido=None if auth.can('movimentacoes.terceiros') else session.get('funcionario_id') or 0)
                except db.ValidationError as e:
                    flash(str(e), 'error')
                    return render_template('devolucao_lote.html', lote=lote, versao=versao_lote(lote))
                _audit(conn, f"DEVOLVER_LOTE lote={lote_id} devolvidas={devolvidas} restantes={restantes}")
                if restantes:
                    flash(f"{devolvidas} ferramenta(s) devolvida(s). {restantes} pendente(s) de devolução ou conferência.", "warning")
                else:
                    flash(f"{devolvidas} ferramenta(s) devolvida(s). Lote concluído.", "success")
                return redirect(url_for("movimentacoes"))
            return render_template("devolucao_lote.html", lote=lote, versao=versao_lote(lote))
        finally:
            conn.close()

    @app.route("/movimentacoes/editar/<lote_id>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('movimentacoes.operar')
    def editar_lote(lote_id):
        conn = _conn()
        try:
            is_admin = auth.can('movimentacoes.corrigir')
            is_priv = auth.can('movimentacoes.terceiros')
            if request.method == 'POST':
                try:
                    chave = validar_operacao()
                    add, corr = db.editar_lote(conn, lote_id,
                        adicionar=[v.strip() for v in request.form.getlist('adicionar_ids') if v.strip()],
                        corrigir=request.form.getlist('corrigir'), quem=session.get('nome', ''),
                        justificativa=request.form.get('justificativa', ''),
                        versao=request.form.get('versao', ''), chave=chave,
                        funcionario_permitido=None if is_priv else session.get('funcionario_id') or 0,
                        pode_corrigir=is_admin)
                except (DomainError, ValueError) as e:
                    flash(str(e) or 'Não foi possível editar o lote.', 'error')
                else:
                    flash(f'Lote atualizado: {add} adicionada(s), {corr} corrigida(s).', 'success')
                    return redirect(url_for('movimentacoes'))
            lote = db.get_lote(conn, lote_id)
            if not lote:
                if request.method == 'GET':
                    flash('Lote não encontrado ou integralmente corrigido.', 'warning')
                    return redirect(url_for('movimentacoes'))
                lote = {'lote_id': lote_id, 'itens': [], 'em_campo': 0, 'total': 0}
            if request.method == 'GET' and lote.get('status') != 'Ativa':
                flash('Este lote já foi concluído. não há o que editar.', 'info')
                return redirect(url_for('movimentacoes'))
            if not is_priv and lote.get('responsavel_id') != session.get('funcionario_id'):
                flash('Você só pode editar movimentações no seu próprio nome.', 'error')
                return redirect(url_for('movimentacoes'))
            selecionadas = request.form.getlist('adicionar_ids')
            disponiveis = [f for f in db.get_ferramentas(conn)
                           if f['status'] == 'Disponível' or str(f['id']) in selecionadas]
            return render_template('editar_lote.html', lote=lote,
                disponiveis=disponiveis, is_admin=is_admin,
                selecionadas=selecionadas, versao=versao_lote(lote))
        finally:
            conn.close()

    @app.route('/movimentacoes/regularizar/<int:mov_id>', methods=['GET', 'POST'])
    @auth.login_required
    @auth.permission_required('movimentacoes.corrigir')
    def regularizar_movimentacao(mov_id):
        from services.regularizacao_movimentacoes import conferencia, regularizar, CONHECIDAS
        if not 0 < mov_id <= 9223372036854775807:
            flash('Identificador de movimentação inválido.', 'error')
            return redirect(url_for('movimentacoes', status='A conferir'))
        conn = _conn()
        try:
            registro = conn.execute('SELECT responsavel_id FROM movimentacoes WHERE id=?', (mov_id,)).fetchone()
            if not registro or not auth.pode_operar('movimentacoes', registro['responsavel_id']):
                return auth.acesso_negado()
            if request.method == 'POST':
                if (not auth.can('movimentacoes.terceiros') and request.form.get('responsavel_id')
                        and request.form.get('responsavel_id') != str(session.get('funcionario_id'))):
                    return auth.acesso_negado('Seu perfil não permite trocar o responsável por outro funcionário.')
                try:
                    resultado = regularizar(conn, mov_id, request.form,
                        quem=session.get('nome') or session.get('username') or 'Administrador',
                        versao=request.form.get('versao', ''), chave=validar_operacao(),
                        funcionario_permitido=None if auth.can('movimentacoes.terceiros') else session.get('funcionario_id') or 0)
                except db.ValidationError as error:
                    flash(str(error), 'error')
                else:
                    flash('Situação regularizada e registrada no histórico.', 'success')
                    if not resultado['ferramenta_atualizada']:
                        flash('A situação atual da ferramenta foi preservada. Confira os demais registros relacionados.'
                              if resultado['ferramenta_cadastrada'] else 'A ferramenta não possui cadastro atual; foi regularizado somente seu registro histórico.', 'info')
                    return redirect(url_for('historico_movimentacoes', lote=resultado['lote_id']))
            try:
                estado = conferencia(conn, mov_id)
            except db.ValidationError as error:
                flash(str(error), 'error')
                return redirect(url_for('movimentacoes', status='A conferir'))
            if estado['mov']['status'] in CONHECIDAS and request.method == 'GET':
                flash('Esta movimentação já tem situação definida.', 'info')
                return redirect(url_for('historico_movimentacoes', lote=estado['lote_id']))
            return render_template('regularizar_movimentacao.html', estado=estado,
                funcionarios=[f for f in db.get_funcionarios(conn, status='Ativo')
                              if auth.can('movimentacoes.terceiros') or f['id'] == session.get('funcionario_id')],
                pode_regularizar=estado['mov']['status'] not in CONHECIDAS)
        finally:
            conn.close()


    @app.route("/documento/retirada/<int:mov_id>")
    @auth.login_required
    @auth.permission_required('relatorios.ver', 'movimentacoes.operar')
    def documento_retirada(mov_id):
        revisao = revisao_solicitada()
        conn = _conn()
        try:
            doc = db.get_documento_retirada(conn, mov_id, revisao=revisao)
            owner = conn.execute('SELECT responsavel_id FROM movimentacoes WHERE id=?', (mov_id,)).fetchone()
            if doc and not auth.pode_comprovante('movimentacoes', owner['responsavel_id'] if owner else None):
                return auth.acesso_negado()
            mov = conn.execute("SELECT * FROM movimentacoes WHERE id=?", (mov_id,)).fetchone()
        finally:
            conn.close()
        if not doc:
            flash("Documento não encontrado.", "warning")
            return redirect(url_for("documentos"))
        return render_template("documento_retirada.html", doc=doc,
                               mov=dict(mov) if mov else {}, empresa=EMPRESA)

    @app.route("/documento/retirada/<int:mov_id>/pdf")
    @auth.login_required
    @auth.permission_required('relatorios.ver', 'movimentacoes.operar')
    def documento_retirada_pdf(mov_id):
        revisao = revisao_solicitada()
        conn = _conn()
        try:
            doc = db.get_documento_retirada(conn, mov_id, revisao=revisao)
            owner = conn.execute('SELECT responsavel_id FROM movimentacoes WHERE id=?', (mov_id,)).fetchone()
            if doc and not auth.pode_comprovante('movimentacoes', owner['responsavel_id'] if owner else None):
                return auth.acesso_negado()
        finally:
            conn.close()
        if not doc:
            flash("Documento não encontrado.", "warning")
            return redirect(url_for("documentos"))
        itens = doc.get("itens") or []
        if itens:
            linhas = [(it.get("label", ""), it.get("origem", "")) for it in itens]
        else:
            linhas = [(doc.get("ferramenta_label", ""), doc.get("origem", ""))]
        rodape_partes = [f"Versão {doc['versao']}. Situação atual: {doc['situacao_atual']}"]
        if doc['versao_historica']:
            rodape_partes.append('VERSÃO HISTÓRICA. Documento substituído; consulte a versão atual')
        if doc.get("motivo"):
            rodape_partes.append(f"Motivo: {doc['motivo']}")
        if doc.get("data_retorno_prev"):
            rodape_partes.append(f"Retorno previsto: {_data_br(doc['data_retorno_prev'])}")
        pdf = build_nf_pdf(
            titulo=('Retirada (ANULADO)' if doc['situacao_atual'] == 'Anulado' else
                    'Retirada (HISTÓRICO)' if doc['versao_historica'] else 'Comprovante de Retirada'),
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
        return _pdf_response(f"comprovante_retirada_{doc.get('numero', mov_id)}_v{doc['versao']}.pdf", pdf)

    @app.route("/documentos")
    @auth.login_required
    @auth.permission_required('relatorios.ver')
    def documentos():
        antes = request.args.get('antes')
        if antes is not None:
            if (not antes.isascii() or not antes.isdecimal() or len(antes) > 19
                    or not 0 < int(antes) <= 9223372036854775807):
                flash('Página inválida. Exibindo os documentos mais recentes.', 'warning')
                return redirect(url_for('documentos'))
            antes = int(antes)
        conn = _conn()
        try:
            docs = db.get_documentos_retirada(conn, limit=51, antes=antes)
        finally:
            conn.close()
        return render_template("documentos.html", docs=docs[:50],
                               tem_mais=len(docs) > 50, antes=antes)
