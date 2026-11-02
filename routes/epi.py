"""Painel de EPI, entregas, fotos e fichas históricas."""
from contextlib import closing
from flask import flash, redirect, render_template, url_for, request, session, abort, send_from_directory

import database as db
import auth
from helpers import _conn, _hoje, _not_found, _pdf_response
from pdf_nf import build_nf_pdf
from brasil import data_br
from services.apresentacao_epi import preparar_entrega
from services import epi, arquivos_epi
from services.consulta_estoque import listar, _normalizar
from services.visibilidade_financeira import para_perfil
from services.estoque import tipo_item
from exceptions import ValidationError
from formularios import validar_operacao, token_operacao
from runtime_config import UPLOADS_PATH


def painel(app, aba=None):
    aba = aba or request.args.get('aba', 'estoque')
    if aba not in ('estoque', 'pessoas', 'entregas', 'devolucoes'):
        aba = 'estoque'
    with closing(_conn()) as conn:
        contexto = listar(conn, 'EPI', request.args.get('filtro', ''), request.args.get('situacao', ''))
        fotos = epi.fotos(conn)
        for item in contexto['items']:
            item['foto_id'] = fotos.get(item['id'])
        if not auth.can('estoque.financeiro'):
            contexto['items'] = [para_perfil(i) for i in contexto['items']]
            for i in contexto['items']:
                i.pop('preco_conferido', None)
                i.pop('total_conferido', None)
            contexto['valor_total'] = None
        parcial = request.headers.get('X-Stock-Fragment') == '1'
        contexto.update(aba=aba, titulo='Equipamentos de proteção', endpoint_lista='estoque_epis',
            tipo_item='EPI', grupos=epi.grupos(contexto['items']))
        # A busca ao digitar substitui só a lista. Não consulta fichas e entregas
        # que não participam desse fragmento.
        if parcial:
            response = app.make_response(render_template('partials/epi_estoque.html', **contexto))
            response.headers['Cache-Control'] = 'no-store'
            response.vary.add('X-Stock-Fragment')
            return response
        todas = epi.entregas(conn)
        pendentes = sum(e['documento_status'] == 'Pendente' for e in todas)
        criticos = listar(conn, 'EPI', '', 'critico')['contagens']['critico']
        filtro = _normalizar(contexto['filtro'])
        funcionarios = db.get_funcionarios_com_epi(conn) if aba == 'pessoas' else []
        funcionarios = [f for f in funcionarios if not filtro or filtro in _normalizar(f['funcionario_nome']+' '+(f['funcao'] or ''))]
        documentos = request.args.get('documentos', '')
        entregas = [e for e in todas if (not documentos or documentos != 'pendentes' or e['documento_status'] == 'Pendente')
            and (not filtro or filtro in _normalizar(' '.join([e['nome'] or '', e['ref'],
                *[i['produto']+' '+(i['ca'] or '') for i in e['itens']]])))]
        devolucoes = epi.devolucoes(conn, entregas_visiveis=todas) if aba == 'devolucoes' else []
        try:
            pagina = max(1, min(100000, int(request.args.get('pagina', 1))))
        except ValueError:
            pagina = 1
        contexto.update(aba=aba, titulo='Equipamentos de proteção', endpoint_lista='estoque_epis',
            tipo_item='EPI', grupos=epi.grupos(contexto['items']), funcionarios=funcionarios,
            entregas=entregas[(pagina-1)*30:pagina*30], n_entregas=len(entregas), pagina=pagina,
            documentos=documentos, devolucoes=devolucoes, pendentes=pendentes, criticos=criticos)
        response = app.make_response(render_template('epi_painel.html', **contexto))
        response.headers['Cache-Control'] = 'no-store'
        response.vary.add('X-Stock-Fragment')
        return response


def _usuario():
    return session.get('nome') or session.get('username') or 'Não informado'


def _pasta():
    return UPLOADS_PATH / 'epi'


def _id(value):
    try:
        return epi.identificador(value)
    except ValidationError:
        abort(404)


def _entrega(conn, ref):
    try:
        return epi.obter_entrega(conn, ref)
    except ValidationError:
        abort(404)


def _selecao():
    ids = request.form.getlist('item_id')
    quantidades = request.form.getlist('quantidade')
    versoes = request.form.getlist('versao')
    if not len(ids) == len(quantidades) == len(versoes) or len(ids) > 1000:
        raise ValidationError('Lista de EPIs inválida. Reabra a entrega.')
    return [{'id': i, 'quantidade': q, 'versao': v} for i,q,v in zip(ids, quantidades, versoes)
            if str(q).strip() not in ('', '0', '0.0', '0,0')]


def register(app):

    @app.route("/epi")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def epi_ficha_lista():
        return painel(app, 'pessoas')

    @app.route('/epi/item/<int:id_>')
    @auth.permission_required('estoque.ver')
    def epi_item(id_):
        id_ = _id(id_)
        with closing(_conn()) as conn:
            item = db.get_estoque_item(conn, id_)
            if not item or tipo_item(item) != 'EPI':
                abort(404)
            foto_id = epi.fotos(conn).get(id_)
            historico = [para_perfil(r, auth.can('estoque.financeiro')) for r in db.get_estoque_movimentos_item(conn, id_, 30)]
            return render_template('epi_item.html', item=para_perfil(item, auth.can('estoque.financeiro')),
                foto_id=foto_id, historico=historico, foto_token=token_operacao(url_for('epi_foto_upload', id_=id_)))

    @app.route('/epi/item/<int:id_>/foto', methods=['POST'])
    @auth.permission_required('estoque.gerenciar')
    def epi_foto_upload(id_):
        id_ = _id(id_)
        with closing(_conn()) as conn:
            try:
                chave = validar_operacao()
                blob, ext, mime = arquivos_epi.preparar(request.files.get('foto'), foto=True)
                arquivos_epi.anexar(conn, _pasta(), blob, ext, mime, _usuario(), estoque_id=id_,
                    versao=request.form.get('versao'), chave=chave)
                flash('Foto do EPI salva.', 'success')
            except (ValidationError, OSError) as error:
                flash(str(error) if isinstance(error, ValidationError) else 'Não foi possível armazenar a foto. Tente novamente.', 'error')
        return redirect(url_for('epi_item', id_=id_))

    @app.route('/epi/arquivo/<int:id_>')
    @auth.permission_required('estoque.ver')
    def epi_arquivo(id_):
        id_ = _id(id_)
        with closing(_conn()) as conn:
            arq = conn.execute('SELECT * FROM epi_arquivos WHERE id=?', (id_,)).fetchone()
            if not arq:
                abort(404)
            if arq['tipo'] == 'comprovante':
                _entrega(conn, arq['entrega_ref'])
            else:
                item = db.get_estoque_item(conn, arq['estoque_id'])
                if not item or tipo_item(item) != 'EPI':
                    abort(404)
            response = send_from_directory(_pasta(), arq['arquivo'], mimetype=arq['mime'],
                as_attachment=arq['tipo'] == 'comprovante',
                download_name=('comprovante-'+(arq['entrega_ref'] or '')+'.'+arq['arquivo'].rsplit('.',1)[-1]) if arq['tipo']=='comprovante' else None)
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response

    @app.route('/epi/entregas/nova', methods=['GET', 'POST'])
    @auth.permission_required('estoque.operar')
    def epi_nova_entrega():
        with closing(_conn()) as conn:
            revisao = None
            if request.method == 'POST':
                try:
                    chave = validar_operacao()
                    selecao = _selecao()
                    if request.form.get('etapa') == 'confirmar' and not request.form.get('editar'):
                        eid = epi.entregar(conn, request.form.get('funcionario_id'), selecao,
                            request.form.get('motivo'), request.form.get('observacoes'), _usuario(), chave=chave)
                        flash('Entrega registrada. O comprovante pode ser impresso e anexado após a assinatura.', 'success')
                        return redirect(url_for('epi_entrega', ref=f'e{eid}'))
                    func, itens, obs = epi.conferir_itens(conn, request.form.get('funcionario_id'), selecao,
                        request.form.get('motivo'), request.form.get('observacoes'))
                    if not request.form.get('editar'):
                        revisao = {'funcionario': func, 'items': itens, 'observacoes': obs, 'motivo': request.form.get('motivo')}
                except ValidationError as error:
                    flash(str(error), 'error')
            items = [para_perfil(i) for i in listar(conn, 'EPI')['items']]
            preenchido = {}
            if request.method == 'POST':
                preenchido = dict(zip(request.form.getlist('item_id'), request.form.getlist('quantidade')))
            return render_template('epi_entrega_nova.html', items=items, revisao=revisao, motivos=epi.MOTIVOS,
                funcionarios=db.get_funcionarios(conn, status='Ativo'), preenchido=preenchido)

    @app.route('/epi/entregas/<ref>')
    @auth.permission_required('estoque.ver')
    def epi_entrega(ref):
        with closing(_conn()) as conn:
            entrega = _entrega(conn, ref)
            anexos = [dict(r) for r in conn.execute('SELECT * FROM epi_arquivos WHERE entrega_ref=? ORDER BY id DESC', (ref,))]
            return render_template('epi_entrega.html', entrega=entrega, anexos=anexos,
                devolucoes=epi.devolucoes(conn, ref),
                anexo_token=token_operacao(url_for('epi_comprovante_upload', ref=ref)),
                devolucao_token=token_operacao(url_for('epi_devolver', ref=ref)))

    @app.route('/epi/entregas/<ref>/comprovante', methods=['POST'])
    @auth.permission_required('estoque.operar')
    def epi_comprovante_upload(ref):
        with closing(_conn()) as conn:
            _entrega(conn, ref)
            try:
                chave = validar_operacao()
                if request.form.get('conferido') != '1':
                    raise ValidationError('Confirme que o documento anexado corresponde à entrega e contém as assinaturas.')
                blob, ext, mime = arquivos_epi.preparar(request.files.get('comprovante'))
                arquivos_epi.anexar(conn, _pasta(), blob, ext, mime, _usuario(), ref=ref,
                    motivo=request.form.get('motivo'), chave=chave)
                flash('Comprovante anexado. As versões anteriores foram preservadas.', 'success')
            except (ValidationError, OSError) as error:
                flash(str(error) if isinstance(error, ValidationError) else 'Falha no armazenamento do comprovante. Tente novamente.', 'error')
        return redirect(url_for('epi_entrega', ref=ref))

    @app.route('/epi/entregas/<ref>/pdf')
    @auth.permission_required('estoque.ver')
    def epi_entrega_pdf(ref):
        with closing(_conn()) as conn:
            entrega = _entrega(conn, ref)
        linhas = [(i['produto']+(f" · {i['item_tamanho']}" if i.get('item_tamanho') else ''),
                   i.get('ca') or 'Não informado', f"{i['quantidade_texto']} {i['unidade']}") for i in entrega['itens']]
        return _pdf_response(f'entrega_epi_{ref}.pdf', build_nf_pdf(
            titulo='Comprovante de entrega de EPI', numero=ref.upper(), data=entrega['itens'][0]['data_texto'],
            dest_titulo='FUNCIONÁRIO', dest_linhas=[entrega['nome'], entrega['funcao'] or '',
                'Entregue por: '+(entrega['usuario'] or 'Não informado'), 'Motivo: '+entrega['motivo']],
            colunas=['EPI / tamanho', 'CA', 'Quantidade'], linhas=linhas, col_widths_mm=[110,35,35],
            rodape='Declaro ter recebido os itens e quantidades discriminados neste comprovante.',
            assinaturas=['Assinatura do funcionário', 'Responsável pela entrega']))

    @app.route('/epi/entregas/<ref>/devolucao', methods=['POST'])
    @auth.permission_required('estoque.operar')
    def epi_devolver(ref):
        with closing(_conn()) as conn:
            _entrega(conn, ref)
            try:
                epi.devolver(conn, ref, request.form.get('movimento_id'), request.form.get('quantidade'),
                    request.form.get('motivo'), _usuario(), chave=validar_operacao())
                flash('Devolução recebida e separada para avaliação. O saldo disponível não aumentou.', 'success')
            except ValidationError as error:
                flash(str(error), 'error')
        return redirect(url_for('epi_entrega', ref=ref))

    @app.route('/epi/devolucoes/<int:id_>/avaliar', methods=['GET','POST'])
    @auth.permission_required('estoque.ajustar')
    def epi_avaliar_devolucao(id_):
        id_ = _id(id_)
        with closing(_conn()) as conn:
            dev = next((d for d in epi.devolucoes(conn) if d['id']==id_), None)
            if not dev:
                abort(404)
            if request.method == 'POST':
                try:
                    epi.avaliar_devolucao(conn, id_, request.form.get('decisao'), request.form.get('parecer'),
                                         _usuario(), chave=validar_operacao())
                    flash('Avaliação registrada com histórico.', 'success')
                    return redirect(url_for('epi_entrega', ref=dev['entrega_ref']))
                except ValidationError as error:
                    flash(str(error), 'error')
            return render_template('epi_devolucao_avaliar.html', devolucao=dev)

    @app.route("/epi/ficha/<int:funcionario_id>")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def epi_ficha(funcionario_id):
        conn = _conn()
        func = db.get_funcionario_retido(conn, funcionario_id)
        if not func:
            return _not_found("Funcionário não encontrado.", "epi_ficha_lista", conn)
        entregas = [preparar_entrega(e) for e in db.get_epi_entregas(conn, funcionario_id)]
        referencias = {i['id']: e['ref'] for e in epi.entregas(conn, funcionario_id) for i in e['itens']}
        for entrega in entregas:
            entrega['entrega_ref'] = referencias.get(entrega['id'])
        conn.close()
        return render_template("epi_ficha.html", func=func, entregas=entregas)

    @app.route("/epi/ficha/<int:funcionario_id>/pdf")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def epi_ficha_pdf(funcionario_id):
        conn = _conn()
        func = db.get_funcionario_retido(conn, funcionario_id)
        if not func:
            conn.close()
            flash("Funcionário não encontrado.", "warning")
            return redirect(url_for("epi_ficha_lista"))
        entregas = [preparar_entrega(e) for e in db.get_epi_entregas(conn, funcionario_id)]
        conn.close()
        linhas = [
            (e["data_texto"],
             e.get("produto", "") + (f" · {e['item_tamanho']}" if e.get('item_tamanho') else ''),
             e.get("ca") or "Não informado",
             f"{e['quantidade_texto']} {e['unidade']}",
             e.get("usuario") or "")
            for e in entregas
        ]
        pdf = build_nf_pdf(
            titulo="Ficha de Entrega de EPI",
            numero=f"FUNC-{funcionario_id}",
            data=_hoje(),
            dest_titulo="FUNCIONÁRIO",
            dest_linhas=[func.get("nome", ""),
                         (f"Função: {func.get('funcao')}" if func.get("funcao") else ""),
                         (f"Desligado. Histórico retido até {data_br(func.get('reter_ate')) or 'Não informada'}"
                          if func.get("excluido_em") else "")],
            colunas=["Data", "EPI", "CA", "Qtd", "Entregue por"],
            linhas=linhas,
            col_widths_mm=[22, 70, 30, 24, 34],
            rodape="Declaro ter recebido os EPIs acima, gratuitamente, e me comprometo a usá-los "
                   "conforme orientação (NR-6).",
            assinaturas=["Assinatura do funcionário", "Responsável pela entrega"],
        )
        return _pdf_response(f"ficha_epi_funcionario_{funcionario_id}.pdf", pdf)
