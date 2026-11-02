"""routes.ferramentas. CRUD ferramentas + componentes + manutenções + categorias/marcas."""
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from formularios import validar_operacao
from services.movimentacoes import pendencia_atual
from helpers import _conn, _audit, _not_found, _handle_lista_simples


def register(app):

    @app.route("/ferramentas")
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
    def ferramentas():
        from services.consulta_ferramentas import listar
        conn = _conn()
        try:
            filtro = request.args.get('filtro', '').strip()
            status = request.args.get('status', '')
            admin = session.get('role') == 'admin'
            pode_editar = auth.can('ferramentas.gerenciar')
            contexto = listar(conn, filtro, status, request.args.get('ferramenta', type=int), True)
            contexto.update(filtro=filtro, status_filtro=status, is_admin=admin,
                pode_editar=pode_editar, pode_movimentar=auth.can('movimentacoes.operar'),
                pendencias=db.get_pendencias_ferramentas(conn))
            template = 'partials/ferramentas_resultados.html' if request.headers.get('X-Tools-Fragment') == '1' else 'ferramentas.html'
            response = app.make_response(render_template(template, **contexto))
            response.headers['Cache-Control'] = 'no-store'
            response.vary.add('X-Tools-Fragment')
            return response
        finally:
            conn.close()

    @app.route("/ferramentas/<int:id_>/nao-devolvida", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('movimentacoes.operar')
    def ferramenta_nao_devolvida(id_):
        conn = _conn()
        try:
            item = db.get_ferramenta(conn, id_)
            if not item:
                flash('Ferramenta não encontrada.', 'warning')
                return redirect(url_for('ferramentas'))
            try:
                mov_escopo, _ = pendencia_atual(conn, id_)
            except db.ValidationError as error:
                flash(str(error), 'error')
                return redirect(url_for('ferramentas', status='Em Uso'))
            if not mov_escopo:
                flash('A ferramenta não possui retirada ativa. Confira o histórico.', 'warning')
                return redirect(url_for('ferramentas'))
            if not auth.pode_operar('movimentacoes', mov_escopo.get('responsavel_id')):
                return auth.acesso_negado()
            if request.method == 'POST':
                try:
                    mudou = db.marcar_nao_devolvida_ferramenta(conn, id_, request.form.get('valor'),
                        justificativa=request.form.get('justificativa', ''), quem=session.get('nome', ''),
                        versao=request.form.get('versao', ''), chave=validar_operacao(),
                        funcionario_permitido=None if auth.can('movimentacoes.terceiros') else session.get('funcionario_id') or 0)
                except db.ValidationError as e:
                    flash(str(e), 'error')
                else:
                    flash('Pendência atualizada.' if mudou else 'A pendência já estava nessa situação.', 'success')
                    return redirect(url_for('ferramentas', status='Em Uso'))
            try:
                mov, versao = pendencia_atual(conn, id_)
            except db.ValidationError as e:
                flash(str(e), 'error')
                mov, versao = None, ''
            if not mov and request.method == 'GET':
                flash('Não há uma retirada ativa única para marcar. Confira as movimentações.', 'warning')
                return redirect(url_for('ferramentas', status='Em Uso'))
            return render_template('pendencia_ferramenta.html', item=item, mov=mov, versao=versao)
        finally:
            conn.close()

    @app.route("/ferramentas/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('ferramentas.gerenciar')
    def nova_ferramenta():
        conn = _conn()
        try:
            if request.method == "POST":
                try:
                    db.insert_ferramenta(conn, request.form.to_dict(), chave=validar_operacao())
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
    @auth.permission_required('ferramentas.gerenciar')
    def editar_ferramenta(id_):
        conn = _conn()
        item = db.get_ferramenta(conn, id_)
        if not item:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        if request.method == "POST":
            form_data = request.form.to_dict()
            try:
                db.update_ferramenta(conn, id_, form_data, versao=request.form.get("versao", ""))
            except db.ValidationError as e:
                flash(str(e), "error")
            else:
                _audit(conn, f"EDIT ferramenta id={id_} {item.get('label','?')}")
                flash("Ferramenta atualizada!", "success")
                conn.close()
                return redirect(url_for("ferramentas"))
        funcs  = db.get_funcionarios(conn, status="Ativo")
        locais = db.locais_disponiveis(conn)
        local_atual = request.form.get('local', item.get('local'))
        if local_atual and local_atual not in locais:
            locais.append(local_atual)
        tipos  = db.get_categorias_ferramenta(conn)
        marcas = db.get_marcas_ferramenta(conn)
        refs   = db.count_ferramenta_refs(conn, id_)
        conn.close()
        return render_template("form_ferramenta.html", item=item, acao="Editar",
                               tipos=tipos, marcas=marcas,
                               funcionarios=funcs, locais=locais, refs=refs)

    @app.route("/ferramentas/excluir/<int:id_>", methods=["POST"])
    @auth.permission_required('ferramentas.excluir')
    def excluir_ferramenta(id_):
        """Admin-only. Preserva manutenções concluídas como histórico."""
        conn = _conn()
        try:
            try:
                summary = db.delete_ferramenta(conn, id_, quem=session.get("nome", ""))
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
                   f"Preservadas: {p['manutencoes']} manutenção(ões) e {p['movimentacoes']} movimentação(ões). Recuperação disponível na lixeira."), "success")
        except Exception as e:
            import logging
            logging.exception("delete ferramenta falhou")
            flash(f"Erro ao excluir: {type(e).__name__}", "error")
        finally:
            conn.close()
        return redirect(url_for("ferramentas"))

    # ── Componentes ───────────────────────────────────────────────
    def tela_pecas(id_, acao):
        from services.ferramentas_pecas import destinar, reavaliar
        conn = _conn()
        try:
            item = db.get_ferramenta(conn, id_)
            if not item:
                flash('Ferramenta não encontrada.', 'warning')
                return redirect(url_for('ferramentas'))
            if request.method == 'POST':
                try:
                    operacao = destinar if acao == 'destinar' else reavaliar
                    operacao(conn, id_, request.form.to_dict(), quem=session.get('nome', ''),
                        versao=request.form.get('versao', ''), chave=validar_operacao())
                except db.ValidationError as e:
                    flash(str(e), 'error')
                else:
                    flash('Ferramenta destinada para peças e bloqueada para uso.' if acao == 'destinar'
                          else 'Reavaliação aberta em Manutenção. A ferramenta continua bloqueada para retirada.', 'success')
                    return redirect(url_for('ferramentas', status='Para peças') if acao == 'destinar' else url_for('manutencoes'))
            eventos = db.rows_to_dict(conn.execute('SELECT * FROM ferramenta_pecas_eventos WHERE ferramenta_ref_id=? ORDER BY id DESC', (id_,)).fetchall())
            return render_template('ferramenta_pecas.html', item=item, acao=acao, eventos=eventos)
        finally:
            conn.close()

    @app.route('/ferramentas/<int:id_>/pecas')
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
    def detalhes_pecas(id_):
        return tela_pecas(id_, 'consulta')

    @app.route('/ferramentas/<int:id_>/destinar-pecas', methods=['GET','POST'])
    @auth.login_required
    @auth.permission_required('manutencoes.operar')
    def destinar_para_pecas(id_):
        return tela_pecas(id_, 'destinar')

    @app.route('/ferramentas/<int:id_>/reavaliar', methods=['GET','POST'])
    @auth.permission_required('manutencoes.reavaliar')
    def reavaliar_ferramenta(id_):
        return tela_pecas(id_, 'reavaliar')

    @app.route("/ferramentas/<int:id_>/componentes")
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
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
    @auth.permission_required('ferramentas.gerenciar')
    def novo_componente(ferramenta_id):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, ferramenta_id)
        if not ferramenta:
            return _not_found("Ferramenta não encontrada.", "ferramentas", conn)
        if request.method == "POST":
            try:
                db.insert_componente(conn, ferramenta_id, request.form.to_dict(), chave=validar_operacao())
            except db.ValidationError as e:
                conn.close()
                flash(str(e), "error")
                return render_template("form_componente.html", ferramenta=ferramenta,
                                       item=None, acao="Novo")
            flash("Componente adicionado!", "success")
            conn.close()
            return redirect(url_for("ver_componentes", id_=ferramenta_id))
        conn.close()
        return render_template("form_componente.html", ferramenta=ferramenta,
                               item=None, acao="Novo")

    @app.route("/componentes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('ferramentas.gerenciar')
    def editar_componente(id_):
        conn = _conn()
        comp = db.get_componente(conn, id_)
        if not comp:
            return _not_found("Componente não encontrado.", "ferramentas", conn)
        ferramenta = db.get_ferramenta(conn, comp.get("ferramenta_id", 0))
        if not ferramenta:
            return _not_found("Ferramenta do componente não existe mais.", "ferramentas", conn)
        if request.method == "POST":
            try:
                db.update_componente(conn, id_, request.form.to_dict(), versao=request.form.get("versao", ""))
            except db.ValidationError as e:
                conn.close()
                flash(str(e), "error")
                return render_template("form_componente.html", ferramenta=ferramenta,
                                       item=comp, acao="Editar")
            flash("Componente atualizado!", "success")
            conn.close()
            return redirect(url_for("ver_componentes", id_=comp["ferramenta_id"]))
        conn.close()
        return render_template("form_componente.html", ferramenta=ferramenta,
                               item=comp, acao="Editar")

    # ── Manutenções ───────────────────────────────────────────────
    @app.route("/manutencoes")
    @auth.login_required
    @auth.permission_required('manutencoes.ver')
    def manutencoes():
        conn = _conn()
        # Pendências nunca são paginadas: nenhuma máquina pode perder o botão
        # de conclusão quando o histórico crescer. Só os encerrados têm limite.
        abertas = db.get_manutencoes(conn, status="Em Manutenção", limit=None)
        concluidas = db.get_manutencoes(conn, status="Concluida", limit=100)
        if not auth.can('manutencoes.financeiro'):
            abertas = [{k:v for k,v in m.items() if k != 'custo'} for m in abertas]
            concluidas = [{k:v for k,v in m.items() if k != 'custo'} for m in concluidas]
        conn.close()
        return render_template("manutencoes.html", abertas=abertas,
                               concluidas=concluidas, limite_historico=100)

    @app.route("/ferramentas/<int:id_>/manutencao/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('manutencoes.operar')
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
    @auth.permission_required('manutencoes.operar')
    def concluir_manutencao(id_):
        from services.manutencoes import versao_conclusao
        conn = _conn()
        try:
            manutencao = db.get_manutencao(conn, id_)
            if not manutencao:
                flash('Manutenção não encontrada.', 'warning')
                return redirect(url_for('manutencoes'))
            if manutencao.get('status') == 'Concluida':
                flash('Esta manutenção já foi concluída.', 'warning')
                return redirect(url_for('manutencoes'))
            if request.method == 'POST':
                form_data = {**request.form.to_dict(), 'resultado':request.form.get('resultado','')}
                try:
                    db.concluir_manutencao(conn, id_, form_data, quem=session.get('nome',''),
                        versao=request.form.get('versao',''), chave=validar_operacao())
                except db.ValidationError as e:
                    flash(str(e), 'error')
                else:
                    _audit(conn, f"MANUT_CONCLUIR id={id_} ferr={manutencao.get('ferramenta_id')} resultado={form_data['resultado']} custo={form_data.get('custo','')}")
                    flash('Manutenção encerrada. Ferramenta destinada para peças e bloqueada para uso.'
                          if form_data['resultado'] == 'Para peças' else 'Manutenção concluída e serviço registrado.', 'success')
                    return redirect(url_for('manutencoes'))
            return render_template('concluir_manutencao.html', manutencao=manutencao,
                versao=versao_conclusao(conn,id_))
        finally:
            conn.close()

    # ── Listas simples: categorias + marcas ───────────────────────
    @app.route("/ferramentas/categorias", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('ferramentas.gerenciar')
    def categorias_ferramenta():
        from services.familias_ferramentas import catalogo, familia_exibida, salvar
        from services.categorias_ferramentas import adicionar, salvar as salvar_categoria, remover
        conn = _conn()
        try:
            if request.method == 'POST':
                try:
                    acao = request.form.get('acao')
                    if acao == 'familia':
                        salvar(conn, request.form.get('nome'), request.form.get('familia'),
                               request.form.get('familia_anterior'))
                        mensagem = 'Família de ferramentas atualizada. Para mudar o cadastro, edite o Nome da categoria.'
                    elif acao == 'categoria':
                        salvar_categoria(conn, request.form.get('categoria_id', type=int),
                            request.form.get('nome'), request.form.get('novo_nome'),
                            request.form.get('familia'), request.form.get('familia_anterior'))
                        mensagem = 'Categoria atualizada nos cadastros. Histórico preservado.'
                    elif acao == 'add':
                        adicionar(conn, request.form.get('nome'))
                        mensagem = 'Categoria adicionada!'
                    elif acao == 'del':
                        remover(conn, request.form.get('nome'))
                        mensagem = 'Categoria removida.'
                    else:
                        raise db.ValidationError('Reabra a página e selecione uma ação válida.')
                except db.ValidationError as error:
                    flash(str(error), 'warning')
                else:
                    _audit(conn, 'CATEGORIA_FERRAMENTA ' + acao + ' ' + request.form.get('nome', '')[:70]
                           + ' -> ' + request.form.get('novo_nome', '')[:70])
                    flash(mensagem, 'success')
                return redirect(url_for('categorias_ferramenta'))
            categorias = catalogo(conn)
            for categoria in categorias:
                categoria['familia_exibida'] = familia_exibida(categoria['nome'], categoria['familia'])
            return render_template('categorias_ferramenta.html', categorias=categorias,
                familias=sorted({c['familia_exibida'] for c in categorias}))
        finally:
            conn.close()

    @app.route("/ferramentas/marcas", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('ferramentas.gerenciar')
    def marcas_ferramenta():
        return _handle_lista_simples(
            db.get_marcas_ferramenta, db.insert_marca_ferramenta,
            db.delete_marca_ferramenta,
            singular="Marca", plural="Marcas",
            endpoint="marcas_ferramenta", icon="fa-trademark",
        )
