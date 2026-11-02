"""routes.estoque. CRUD estoque + entrada/saída/histórico."""
from flask import render_template, request, redirect, url_for, flash, session, send_from_directory, abort
from pathlib import Path

import database as db
import auth
from helpers import _conn, _not_found, _delete_handler, _estoque_movimento_handler
from exceptions import ValidationError
from formularios import validar_operacao
from services.estoque import ajustar, tipo_item as classificar_item
from services import fotos_estoque
from services.visibilidade_financeira import para_perfil, dados_cadastro
from services.consulta_estoque import listar


def register(app):

    def _pasta_fotos():
        from runtime_config import UPLOADS_PATH
        return Path(app.config.get('UPLOAD_FOLDER', UPLOADS_PATH)) / 'estoque_fotos'

    def _dados_foto():
        arquivo = request.files.get('foto')
        return fotos_estoque.preparar(arquivo) if arquivo and arquivo.filename else None

    def _endpoint_tipo(tipo_item):
        return {
            "EPI": "estoque_epis", "Uniforme": "estoque_uniformes"
        }.get(tipo_item, "estoque")

    def _listar(tipo_item, titulo, subtitulo, icone):
        conn = _conn()
        try:
            contexto = listar(conn, tipo_item, request.args.get('filtro', ''), request.args.get('situacao', ''))
            if not auth.can('estoque.financeiro'):
                contexto['items'] = [para_perfil(i) for i in contexto['items']]
                for i in contexto['items']:
                    i.pop('preco_conferido', None)
                    i.pop('total_conferido', None)
                contexto['valor_total'] = None
            contexto.update(tipo_item=tipo_item, titulo=titulo, subtitulo=subtitulo, icone=icone,
                            endpoint_lista=_endpoint_tipo(tipo_item))
            parcial = request.headers.get('X-Stock-Fragment') == '1'
            response = app.make_response(render_template(
                'partials/estoque_resultados.html' if parcial else 'estoque.html', **contexto))
            response.headers['Cache-Control'] = 'no-store'
            response.vary.add('X-Stock-Fragment')
            return response
        finally:
            conn.close()

    @app.route("/estoque")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def estoque():
        return _listar("Estoque", "Estoque", "Materiais e insumos gerais", "fa-warehouse")

    @app.route("/estoque/epis")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def estoque_epis():
        from routes.epi import painel
        return painel(app)

    @app.route("/estoque/uniformes")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def estoque_uniformes():
        return _listar("Uniforme", "Uniformes", "Peças controladas por tamanho e funcionário", "fa-shirt")

    @app.route("/estoque/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('estoque.gerenciar')
    def novo_estoque():
        conn = _conn()
        item = None
        if request.method == "POST":
            dados = dados_cadastro(request.form, auth.can('estoque.financeiro'))
            dados.pop('foto_arquivo', None)
            item = dados
            try:
                chave = validar_operacao()
                novo_id = db.insert_estoque(conn, dados, usuario=session.get('nome', ''), chave=chave,
                    foto=_dados_foto(), pasta_fotos=_pasta_fotos())
                flash("Item adicionado ao estoque!", "success")
                if dados.get('tipo_item') == 'EPI':
                    return redirect(url_for('epi_item', id_=novo_id))
                if (dados.get('tipo_item') or 'Estoque') == 'Estoque':
                    return redirect(url_for('estoque_item', id_=novo_id))
                return redirect(url_for(_endpoint_tipo(dados.get("tipo_item"))))
            except ValidationError as error:
                flash(str(error), 'error')
            except OSError:
                flash('Não foi possível armazenar a foto. Nenhum cadastro foi salvo. Selecione a foto e tente novamente.', 'error')
            finally:
                conn.close()
        tipo_item = request.args.get("tipo", "Estoque")
        if tipo_item not in db.TIPOS_ESTOQUE:
            tipo_item = "Estoque"
        conn.close()
        return render_template("form_estoque_detalhado.html", item=item, acao="Novo", tipo_item=tipo_item)

    @app.route("/estoque/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('estoque.gerenciar')
    def editar_estoque(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        if not item:
            return _not_found("Item não encontrado.", "estoque", conn)
        if request.method == "POST":
            dados = dados_cadastro(request.form, auth.can('estoque.financeiro'))
            dados.pop('foto_arquivo', None)
            try:
                chave = validar_operacao()
                if 'versao' not in dados:
                    raise ValidationError('Reabra o cadastro antes de salvar.')
                db.update_estoque(conn, id_, dados, usuario=session.get('nome', ''),
                                  versao=dados['versao'], chave=chave, foto=_dados_foto(),
                                  remover_foto=request.form.get('remover_foto') == '1', pasta_fotos=_pasta_fotos())
                flash("Item atualizado! O saldo foi preservado.", "success")
                if dados.get('tipo_item') == 'EPI':
                    return redirect(url_for('epi_item', id_=id_))
                if (dados.get('tipo_item') or item.get('tipo_item')) == 'Estoque':
                    return redirect(url_for('estoque_item', id_=id_))
                return redirect(url_for(_endpoint_tipo(dados.get("tipo_item"))))
            except ValidationError as error:
                flash(str(error), 'error')
                # Preserva o que foi digitado; mantém a versão antiga para impedir
                # que um segundo clique sobrescreva alterações feitas por outra pessoa.
                item = {**item, **dados, 'quantidade': item['quantidade']}
            except OSError:
                flash('Não foi possível armazenar a foto. Nenhuma alteração foi salva. Selecione a foto e tente novamente.', 'error')
                item = {**item, **dados, 'quantidade': item['quantidade']}
            finally:
                conn.close()
        conn.close()
        return render_template("form_estoque_detalhado.html", item=item, acao="Editar",
                               tipo_item=item.get("tipo_item") or "Estoque")

    @app.route('/estoque/item/<int:id_>')
    @auth.permission_required('estoque.ver')
    def estoque_item(id_):
        conn = _conn()
        try:
            item = db.get_estoque_item(conn, id_)
            if not item:
                abort(404)
            if classificar_item(item) == 'EPI':
                return redirect(url_for('epi_item', id_=id_))
            historico = [para_perfil(r, auth.can('estoque.financeiro')) for r in db.get_estoque_movimentos_item(conn, id_, 6)]
            return render_template('estoque_item.html', item=para_perfil(item, auth.can('estoque.financeiro')),
                historico=historico, voltar_endpoint=_endpoint_tipo(classificar_item(item)))
        finally:
            conn.close()

    @app.route('/estoque/item/<int:id_>/foto')
    @auth.permission_required('estoque.ver')
    def estoque_foto(id_):
        conn = _conn()
        try:
            item = db.get_estoque_item(conn, id_)
            if not item or not item.get('foto_arquivo'):
                abort(404)
            response = send_from_directory(_pasta_fotos(), item['foto_arquivo'], mimetype='image/jpeg')
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response
        finally:
            conn.close()

    @app.route("/estoque/<int:id_>/entrada", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('estoque.operar')
    def estoque_entrada(id_):
        return _estoque_movimento_handler(id_, 'entrada')

    @app.route("/estoque/<int:id_>/saida", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('estoque.operar')
    def estoque_saida(id_):
        return _estoque_movimento_handler(id_, 'saida')

    @app.route("/estoque/<int:id_>/historico")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def estoque_historico(id_):
        conn = _conn()
        item = db.get_estoque_item(conn, id_)
        if not item:
            return _not_found("Item não encontrado.", "estoque", conn)
        historico = [para_perfil(r, auth.can('estoque.financeiro'))
                     for r in db.get_estoque_movimentos_item(conn, id_, 100)]
        conn.close()
        return render_template("form_estoque_mov.html", item=item, tipo="Histórico",
                               historico=historico,
                               voltar_endpoint=_endpoint_tipo(item.get("tipo_item")))

    @app.route('/estoque/<int:id_>/ajuste', methods=['GET', 'POST'])
    @auth.permission_required('estoque.ajustar')
    def estoque_ajuste(id_):
        conn = _conn()
        try:
            item = db.get_estoque_item(conn, id_)
            if not item:
                return _not_found('Item não encontrado.', 'estoque', conn)
            if request.method == 'POST':
                try:
                    chave = validar_operacao()
                    if 'versao' not in request.form:
                        raise ValidationError('Reabra o ajuste antes de confirmar.')
                    ajustar(conn, id_, request.form.get('quantidade'), request.form.get('motivo'),
                            session.get('nome', ''), versao=request.form['versao'], chave=chave)
                    flash('Ajuste registrado com justificativa e histórico.', 'success')
                    return redirect(url_for('estoque_historico', id_=id_))
                except ValidationError as error:
                    flash(str(error), 'error')
            return render_template('form_estoque_ajuste.html', item=item,
                                   voltar_endpoint=_endpoint_tipo(item.get('tipo_item')))
        finally:
            conn.close()

    @app.route("/estoque/excluir/<int:id_>", methods=["POST"])
    @auth.permission_required('estoque.excluir')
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
