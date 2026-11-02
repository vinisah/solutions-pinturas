"""routes.funcionarios. CRUD funcionários + análise."""
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth
from helpers import _conn, _not_found, _audit
from exceptions import ValidationError


def register(app):

    @app.route("/funcionarios")
    @auth.login_required
    @auth.permission_required('funcionarios.ver')
    def funcionarios():
        conn = _conn()
        try:
            filtro = request.args.get("filtro", "")
            items = db.get_funcionarios(conn, filtro=filtro)
            selecionado = request.args.get('funcionario', type=int)
            if selecionado is not None:
                items = [i for i in items if i['id'] == selecionado]
            return render_template("funcionarios.html", items=items, filtro=filtro)
        finally:
            conn.close()

    @app.route("/funcionarios/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('funcionarios.gerenciar')
    def novo_funcionario():
        conn = _conn()
        try:
            item = None
            if request.method == "POST":
                item = request.form.to_dict()
                try:
                    from formularios import validar_operacao
                    db.insert_funcionario(conn, item, chave=validar_operacao(), quem=session.get('nome',''))
                    flash("Funcionário cadastrado!", "success")
                    return redirect(url_for("funcionarios"))
                except ValidationError as error:
                    conn.rollback()
                    flash(str(error), "error")
            return render_template("form_funcionario.html", item=item, acao="Novo")
        finally:
            conn.close()

    @app.route("/funcionarios/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('funcionarios.gerenciar')
    def editar_funcionario(id_):
        conn = _conn()
        try:
            item = db.get_funcionario(conn, id_)
            if not item:
                return _not_found("Funcionário não encontrado.", "funcionarios")
            if request.method == "POST":
                item = {**item, **request.form.to_dict()}
                try:
                    db.update_funcionario(conn, id_, item, versao=request.form.get('versao',''), quem=session.get('nome',''))
                    flash("Funcionário atualizado!", "success")
                    return redirect(url_for("funcionarios"))
                except ValidationError as error:
                    conn.rollback()
                    flash(str(error), "error")
            return render_template("form_funcionario.html", item=item, acao="Editar")
        finally:
            conn.close()

    @app.route("/funcionarios/excluir/<int:id_>", methods=["GET", "POST"])
    @auth.permission_required('funcionarios.excluir')
    def excluir_funcionario(id_):
        conn = _conn()
        try:
            item = db.get_funcionario(conn,id_)
            if not item and (request.method=='GET' or not request.form.get('operacao_token')):
                return _not_found('Funcionário não encontrado.','funcionarios')
            if request.method=='POST':
                try:
                    from formularios import validar_operacao
                    resultado = db.delete_funcionario(conn,id_,quem=session.get('nome',''),
                        versao=request.form.get('versao',''),chave=validar_operacao())
                    _audit(conn,f"DELETE funcionario id={id_} modo={resultado['modo']}")
                    flash('Solicitação confirmada. Cadastro retirado da operação e preservado nas fichas de entregas pessoais.'
                          if resultado['modo']=='retido' else
                          'Solicitação de exclusão confirmada. A recuperação fica disponível na lixeira; reenvios não afetam um cadastro já restaurado.','success')
                    return redirect(url_for('funcionarios'))
                except ValidationError as error:
                    flash(str(error),'error')
                    if not item:
                        return redirect(url_for('funcionarios'))
            return render_template('funcionario_excluir.html',item=item,
                versao=request.form.get('versao','') if request.method=='POST' else item['versao'])
        finally:
            conn.close()

    @app.route('/funcionarios/desligados')
    @auth.admin_required
    def funcionarios_desligados():
        conn = _conn()
        try:
            antes = request.args.get('antes','')
            if antes and (not antes.isascii() or not antes.isdecimal() or len(antes)>19 or not 0<int(antes)<=9223372036854775807):
                flash('Filtro inválido. A lista foi reaberta.','warning')
                return redirect(url_for('funcionarios_desligados'))
            itens = conn.execute('''SELECT id,nome,funcao,excluido_em,reter_ate FROM funcionarios
                WHERE excluido_em IS NOT NULL AND date(reter_ate)>=hoje_br()'''
                + (' AND id<?' if antes else '')+' ORDER BY id DESC LIMIT 51',
                (int(antes),) if antes else ()).fetchall()
            return render_template('funcionarios_desligados.html',itens=itens[:50],mais=len(itens)>50)
        finally:
            conn.close()

    @app.route('/funcionarios/recuperacoes')
    @auth.admin_required
    def historico_recuperacoes_funcionarios():
        from services.funcionarios import consultar_recuperacoes
        conn = _conn()
        try:
            try:
                itens,mais = consultar_recuperacoes(conn,request.args.get('antes'))
            except ValidationError as error:
                flash(str(error),'error')
                return redirect(url_for('historico_recuperacoes_funcionarios'))
            return render_template('funcionarios_recuperacoes.html',itens=itens,mais=mais)
        finally:
            conn.close()

    @app.route('/funcionarios/<int:id_>/recuperar',methods=['GET','POST'])
    @auth.admin_required
    def recuperar_funcionario(id_):
        conn = _conn()
        try:
            if request.method=='POST':
                try:
                    from formularios import validar_operacao
                    from services.funcionarios import recuperar_desligado
                    recuperar_desligado(conn,id_,request.form.get('motivo'),session.get('nome',''),
                        versao=request.form.get('versao',''),chave=validar_operacao())
                    flash('Recuperação confirmada. O cadastro voltou como Inativo; confira os dados antes de ativá-lo.','success')
                    return redirect(url_for('funcionarios'))
                except ValidationError as error:
                    flash(str(error),'error')
            item = conn.execute('''SELECT * FROM funcionarios WHERE id=? AND excluido_em IS NOT NULL
                AND date(reter_ate)>=hoje_br()''',(id_,)).fetchone()
            if not item:
                return _not_found('Cadastro desligado não disponível.','funcionarios_desligados')
            return render_template('funcionario_recuperar.html',item=item,
                versao=request.form.get('versao','') if request.method=='POST' else item['versao'])
        finally:
            conn.close()

    @app.route('/funcionarios/historico')
    @auth.admin_required
    def historico_funcionarios():
        from services.funcionarios import consultar_eventos
        conn = _conn()
        try:
            try:
                itens, mais = consultar_eventos(conn, request.args.get('antes'))
            except ValidationError as error:
                flash(str(error), 'error')
                return redirect(url_for('historico_funcionarios'))
            return render_template('funcionarios_historico.html', itens=itens, mais=mais)
        finally:
            conn.close()

    @app.route("/analise-funcionarios")
    @auth.login_required
    @auth.permission_required('funcionarios.ver')
    def analise_funcionarios():
        conn   = _conn()
        try:
            scores = db.get_analise(conn)
            scores.sort(key=lambda s: (s['funcionario']['nome'] or '').casefold())
        finally:
            conn.close()
        return render_template("analise.html", scores=scores)
