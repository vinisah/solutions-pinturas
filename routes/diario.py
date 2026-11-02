"""routes.diario. Diário de Obras + cadastros de clientes/equipes/setores.

Preenchimento mobile-first pelo encarregado; fluxo Rascunho → Enviado →
Aprovado/Correção; saída WhatsApp + PDF. Fotos: comprimidas no navegador;
o servidor confere conteúdo, formato, resolução e tamanho. Arquivos ficam
fora da pasta pública e são servidos por rota autenticada.
"""
import os
import secrets
from itertools import zip_longest

from flask import (render_template, request, redirect, url_for, flash,
                   session, send_from_directory)

import database as db
import auth
from helpers import _conn, _audit, _not_found, _pdf_response
from exceptions import ValidationError
from runtime_config import UPLOADS_PATH
from constants import (DIARIO_STATUS, DIARIO_STATUS_AREA, DIARIO_CLIMA,
                       DIARIO_MAX_FOTOS, DIARIO_FOTO_MAX_BYTES,
                       DIARIO_TIPOS_PENDENCIA, DIARIO_CATEGORIAS_FOTO,
                       DIARIO_SETOR_STATUS, DIARIO_SERVICOS_PADRAO,
                       DIARIO_MATERIAIS_SUGERIDOS, DIARIO_CORES_SUGERIDAS)

_FOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _uploads_dir():
    """Pasta de fotos FORA de static/. senão o Flask serviria /static/uploads/...
    sem login, furando o gate de permissão. Servida só via rota autenticada
    (diario_foto). Fica fora do deploy (raiz não está em UPLOAD_DIRS)."""
    base = str(UPLOADS_PATH / "diarios")
    os.makedirs(base, exist_ok=True)
    return base


def _form_filhos(validar=True):
    """Extrai as listas-filhas dos arrays paralelos do form."""
    f = request.form
    def linhas(*colunas):
        if validar and len({len(c) for c in colunas}) > 1:
            raise ValidationError('Há uma linha incompleta no formulário. Confira os campos antes de salvar.')
        return zip_longest(*colunas, fillvalue='')
    servicos = [{"descricao": d, "local": l, "percentual": p or None, "obs": o}
                for d, l, p, o in linhas(f.getlist("serv_desc"), f.getlist("serv_local"),
                                      f.getlist("serv_pct"), f.getlist("serv_obs"))]
    efetivo = [{"funcionario_id": fid or None, "nome": n, "funcao": fu,
                "hora_inicio": hi, "hora_fim": hf, "obs": ""}
               for fid, n, fu, hi, hf in linhas(f.getlist("efe_fid"), f.getlist("efe_nome"),
                                             f.getlist("efe_funcao"), f.getlist("efe_hi"),
                                             f.getlist("efe_hf"))]
    materiais = [{"material": m, "quantidade": q, "unidade": u, "cor": c, "obs": ""}
                 for m, q, u, c in linhas(f.getlist("mat_nome"), f.getlist("mat_qtd"),
                                       f.getlist("mat_un"), f.getlist("mat_cor"))]
    pendencias = [{"tipo": t, "descricao": de, "responsavel": r, "prazo": pz,
                   "status": st or "Aberta"}
                  for t, de, r, pz, st in linhas(f.getlist("pen_tipo"), f.getlist("pen_desc"),
                                              f.getlist("pen_resp"), f.getlist("pen_prazo"),
                                              f.getlist("pen_status"))]
    return servicos, efetivo, materiais, pendencias


def _form_prefill():
    """Reconstrói um 'item' na forma que form_diario.html espera, a partir do
    que foi enviado. pra repopular a tela quando o salvamento falha (não perder
    o que o encarregado digitou). Sem 'id' (é rascunho não salvo)."""
    f = request.form
    servicos, efetivo, materiais, pendencias = _form_filhos(validar=False)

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
        "equipes": db.get_equipes(conn),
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


def _opcoes_equipe(conn, item, membros_ids):
    selecionados = set(membros_ids)
    if item and item.get('encarregado_id'):
        selecionados.add(str(item['encarregado_id']))
    rows = conn.execute('SELECT id,nome,status,excluido_em FROM funcionarios ORDER BY nome').fetchall()
    opcoes = []
    for row in rows:
        f = dict(row)
        f['disponivel'] = f['status'] == 'Ativo' and not f['excluido_em']
        if f['disponivel'] or str(f['id']) in selecionados:
            opcoes.append(f)
    encontrados = {str(f['id']) for f in opcoes}
    for valor in sorted(selecionados - encontrados):
        opcoes.append({'id':valor, 'nome':'Seleção indisponível: ' + valor,
                       'disponivel':False})
    return opcoes


def register(app):

    # ── CLIENTES ─────────────────────────────────────────────────
    @app.route("/clientes")
    @auth.login_required
    @auth.permission_required('apoio_obras.ver')
    def clientes():
        from services.documentos_brasileiros import documento_a_conferir
        conn = _conn()
        try:
            items = db.get_clientes(conn)
            for item in items:
                item['documento_a_conferir'] = documento_a_conferir(item.get('cnpj_cpf'))
        finally:
            conn.close()
        return render_template("clientes.html", items=items)

    @app.route("/clientes/novo", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.gerenciar')
    def novo_cliente():
        item = None
        if request.method == "POST":
            from formularios import validar_operacao
            item = {**request.form.to_dict(), 'ativo':1}
            conn = _conn()
            try:
                db.insert_cliente(conn, item, chave=validar_operacao())
                _audit(conn, f"CLIENTE_NOVO {request.form.get('nome', '')}")
                flash("Cliente cadastrado!", "success")
            except ValidationError as e:
                flash(str(e), "error")
            else:
                return redirect(url_for("clientes"))
            finally:
                conn.close()
        return render_template("form_cliente.html", item=item, acao="Novo")

    @app.route("/clientes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.gerenciar')
    def editar_cliente(id_):
        from services.documentos_brasileiros import documento_a_conferir
        conn = _conn()
        try:
            item = db.get_cliente(conn, id_)
            if not item:
                flash("Cliente não encontrado.", "error")
                return redirect(url_for('clientes'))
            legado_a_conferir = documento_a_conferir(item.get('cnpj_cpf'))
            if request.method == "POST":
                item = {**item, **request.form.to_dict(), 'ativo':request.form.get('ativo', '0')}
                try:
                    db.update_cliente(conn, id_, item, versao=request.form.get('versao', ''))
                    flash("Cliente atualizado!", "success")
                    if documento_a_conferir(item.get('cnpj_cpf')):
                        flash('O CPF/CNPJ anterior foi preservado e continua a conferir.', 'warning')
                except ValidationError as e:
                    flash(str(e), "error")
                else:
                    return redirect(url_for("clientes"))
            return render_template("form_cliente.html", item=item, acao="Editar",
                                   documento_a_conferir=legado_a_conferir)
        finally:
            conn.close()

    @app.route("/clientes/excluir/<int:id_>", methods=["POST"])
    @auth.permission_required('apoio_obras.excluir')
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
    @auth.permission_required('apoio_obras.ver')
    def equipes():
        conn = _conn()
        items = db.get_equipes(conn)
        conn.close()
        return render_template("equipes.html", items=items)

    @app.route("/equipes/nova", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.gerenciar')
    def nova_equipe():
        from formularios import validar_operacao
        conn = _conn()
        item, membros_ids = None, []
        try:
            if request.method == "POST":
                item = {**request.form.to_dict(), 'ativo':1}
                membros_ids = request.form.getlist('membros')
                try:
                    equipe_id = db.insert_equipe(conn, item, membros_ids, chave=validar_operacao())
                except ValidationError as error:
                    flash(str(error), 'error')
                else:
                    _audit(conn, f'EQUIPE_NOVA id={equipe_id}')
                    flash('Equipe cadastrada!', 'success')
                    return redirect(url_for('equipes'))
            funcs = _opcoes_equipe(conn, item, membros_ids)
        finally:
            conn.close()
        return render_template('form_equipe.html', item=item, acao='Nova',
                               funcionarios=funcs, membros_ids=membros_ids)

    @app.route("/equipes/editar/<int:id_>", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.gerenciar')
    def editar_equipe(id_):
        conn = _conn()
        try:
            item = db.get_equipe(conn, id_)
            if not item:
                flash('Equipe não encontrada.', 'error')
                return redirect(url_for('equipes'))
            membros_ids = [str(m['funcionario_id']) for m in item['membros']]
            if request.method == 'POST':
                item = {**item, **request.form.to_dict(),
                        'ativo':request.form.get('ativo','0'), 'versao':request.form.get('versao','')}
                membros_ids = request.form.getlist('membros')
                try:
                    db.update_equipe(conn, id_, item, membros_ids, versao=item['versao'])
                except ValidationError as error:
                    flash(str(error), 'error')
                else:
                    flash('Equipe atualizada!', 'success')
                    return redirect(url_for('equipes'))
            funcs = _opcoes_equipe(conn, item, membros_ids)
        finally:
            conn.close()
        return render_template('form_equipe.html', item=item, acao='Editar',
                               funcionarios=funcs, membros_ids=membros_ids)

    @app.route("/equipes/excluir/<int:id_>", methods=["POST"])
    @auth.permission_required('apoio_obras.excluir')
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
    @app.get('/setores')
    @auth.permission_required('apoio_obras.ver')
    def setores():
        conn = _conn()
        try:
            obras = conn.execute('SELECT id,nome FROM obras ORDER BY nome').fetchall()
            return render_template('setores.html', obras=obras)
        finally:
            conn.close()

    @app.route("/obras/<int:obra_id>/setores", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.ver')
    def obra_setores(obra_id):
        if request.method == 'POST' and not auth.can('apoio_obras.gerenciar'):
            return auth.acesso_negado()
        conn = _conn()
        try:
            obra = db.get_obra(conn, obra_id)
            if not obra:
                return _not_found("Obra não encontrada.", "setores")
            if request.method == "POST":
                try:
                    from formularios import validar_operacao
                    db.insert_setor(conn, obra_id, request.form.to_dict(), chave=validar_operacao(), quem=session.get('nome',''))
                    flash("Setor adicionado!", "success")
                except ValidationError as e:
                    flash(str(e), "error")
                else:
                    return redirect(url_for("obra_setores", obra_id=obra_id))
            setores = db.get_setores_obra(conn, obra_id)
            return render_template("obra_setores.html", obra=obra, setores=setores,
                                   status_opcoes=DIARIO_SETOR_STATUS)
        finally:
            conn.close()

    @app.route('/setores/historico')
    @auth.login_required
    @auth.permission_required('apoio_obras.ver')
    def historico_setores():
        from services.setores import consultar_eventos
        conn = _conn()
        try:
            try:
                itens, mais = consultar_eventos(conn, request.args.get('antes'))
            except ValidationError as error:
                flash(str(error), 'error')
                return redirect(url_for('historico_setores'))
            return render_template('setores_historico.html', itens=itens, mais=mais)
        finally:
            conn.close()

    @app.route("/setores/<int:id_>/excluir", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('apoio_obras.excluir_setores')
    def excluir_setor(id_):
        conn = _conn()
        try:
            setor = conn.execute('SELECT s.*,o.nome AS obra_nome FROM obra_setores s JOIN obras o ON o.id=s.obra_id WHERE s.id=?',(id_,)).fetchone()
            if request.method == 'GET':
                if not setor:
                    return _not_found('Setor não encontrado.','obras')
                return render_template('setor_excluir.html',setor=setor,versao=setor['versao'])
            try:
                from formularios import validar_operacao
                obra_id = db.delete_setor(conn,id_,quem=session.get('nome',''),
                    versao=request.form.get('versao',''),chave=validar_operacao())
                flash('Exclusão já confirmada. O setor foi enviado à lixeira; se foi restaurado depois, este reenvio não o exclui novamente.','success')
                return redirect(url_for('obra_setores',obra_id=obra_id))
            except ValidationError as e:
                flash(str(e),'error')
                if setor:
                    return render_template('setor_excluir.html',setor=setor,versao=request.form.get('versao',''))
                return redirect(url_for('obras'))
        finally:
            conn.close()

    # ── DIÁRIOS ──────────────────────────────────────────────────
    @app.route('/diarios/historico')
    @auth.login_required
    @auth.permission_required('diario.ver')
    def historico_diarios():
        from services.diarios import consultar_eventos
        conn = _conn()
        try:
            try:
                eventos, tem_mais = consultar_eventos(conn,request.args.get('diario'),request.args.get('antes'))
            except ValidationError as error:
                return str(error), 400
        finally:
            conn.close()
        return render_template('historico_diarios.html',eventos=eventos,tem_mais=tem_mais,
                               diario=request.args.get('diario'),antes=request.args.get('antes'))

    @app.route("/diarios")
    @auth.login_required
    @auth.permission_required('diario.ver')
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
    @auth.permission_required('diario.operar')
    def novo_diario():
        conn = _conn()
        if request.method == "POST":
            try:
                form = request.form.to_dict()
                form["responsavel"] = session.get("nome") or session.get("username", "")
                from services.diarios import salvar
                from formularios import validar_operacao
                novo_id = salvar(conn, form, _form_filhos(), form["responsavel"], chave=validar_operacao())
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
    @auth.permission_required('diario.ver')
    def diario_detalhe(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        if not d:
            return _not_found("Diário não encontrado.", "diarios", conn)
        whatsapp = db.diario_whatsapp_text(d)
        conn.close()
        from formularios import token_operacao
        return render_template("diario_detalhe.html", d=d, whatsapp=whatsapp,
                               fotos_token=token_operacao(url_for('diario_foto_upload',id_=id_)),
                               categorias_foto=DIARIO_CATEGORIAS_FOTO,
                               max_fotos=DIARIO_MAX_FOTOS)

    @app.route("/diarios/<int:id_>/editar", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('diario.operar')
    def editar_diario(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        if not d:
            return _not_found("Diário não encontrado.", "diarios", conn)
        if request.method == "POST":
            try:
                from services.diarios import salvar
                from formularios import validar_operacao
                salvar(conn, request.form.to_dict(), _form_filhos(), id_=id_,
                       chave=validar_operacao(), versao=request.form.get('versao',''))
                flash("Diário atualizado!", "success")
                conn.close()
                return redirect(url_for("diario_detalhe", id_=id_))
            except (ValidationError, ValueError) as e:
                flash(str(e), "error")
                d = {**d, **_form_prefill()}
                d['versao'] = request.form.get('versao','')
        cat = _catalogos(conn)
        conn.close()
        return render_template("form_diario.html", item=d, acao="Editar", **cat)

    def _conferir_transicao(id_, acao):
        from services.diarios import transicionar
        from formularios import validar_operacao
        conn = _conn()
        try:
            d = db.get_diario(conn, id_)
            if not d:
                flash('Diário não encontrado.', 'error')
                return redirect(url_for('diarios'))
            versao = request.form.get('versao','') if request.method == 'POST' else d['versao']
            obs = request.form.get('obs','')
            if request.method == 'POST':
                try:
                    transicionar(conn, id_, acao, session.get('nome') or session.get('username',''),
                                 obs, versao=versao, chave=validar_operacao())
                except ValidationError as error:
                    flash(str(error), 'error')
                else:
                    flash('Operação confirmada no diário.', 'success')
                    return redirect(url_for('diario_detalhe', id_=id_))
            return render_template('diario_conferir.html', d=d, acao=acao, versao=versao, obs=obs)
        finally:
            conn.close()

    @app.route("/diarios/<int:id_>/enviar", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('diario.operar')
    def enviar_diario(id_):
        return _conferir_transicao(id_, 'Enviar')

    @app.route("/diarios/<int:id_>/aprovar", methods=["GET", "POST"])
    @auth.permission_required('diario.aprovar')
    def aprovar_diario(id_):
        return _conferir_transicao(id_, 'Aprovar')

    @app.route("/diarios/<int:id_>/correcao", methods=["GET", "POST"])
    @auth.permission_required('diario.aprovar')
    def correcao_diario(id_):
        return _conferir_transicao(id_, 'Pedir correção')

    @app.route("/diarios/<int:id_>/duplicar", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('diario.operar')
    def duplicar_diario(id_):
        from formularios import validar_operacao
        conn = _conn()
        try:
            d = db.get_diario(conn,id_)
            if not d:
                flash('Diário não encontrado.','error')
                return redirect(url_for('diarios'))
            versao = request.form.get('versao','') if request.method == 'POST' else d['versao']
            if request.method == 'POST':
                try:
                    novo_id = db.duplicar_diario(conn,id_,session.get('nome') or session.get('username',''),
                                                versao=versao,chave=validar_operacao())
                except ValidationError as error:
                    flash(str(error),'error')
                else:
                    flash('Novo rascunho criado. Confira os serviços e preencha as condições do novo dia.','success')
                    return redirect(url_for('editar_diario',id_=novo_id))
            return render_template('diario_conferir.html',d=d,acao='Duplicar',versao=versao,obs='')
        finally:
            conn.close()

    @app.route("/diarios/<int:id_>/excluir", methods=["GET", "POST"])
    @auth.permission_required('diario.excluir')
    def excluir_diario(id_):
        conn = _conn()
        try:
            if request.method == 'POST':
                try:
                    from formularios import validar_operacao
                    db.delete_diario(conn,id_,session.get('username',''),
                                     versao=request.form.get('versao',''),chave=validar_operacao())
                except ValidationError as error:
                    flash(str(error),'error')
                else:
                    _audit(conn,f'DIARIO_EXCLUSAO_CONFIRMADA #{id_}')
                    flash('Envio à lixeira confirmado. Repetir esta confirmação não exclui um diário restaurado.','success')
                    return redirect(url_for('diarios'))
            d = db.get_diario(conn,id_)
            if not d:
                flash('Diário não encontrado.','warning')
                return redirect(url_for('diarios'))
            return render_template('diario_excluir.html',d=d,
                versao=request.form.get('versao','') if request.method=='POST' else d['versao'])
        finally:
            conn.close()

    # ── FOTOS ────────────────────────────────────────────────────
    @app.route("/diarios/<int:id_>/fotos", methods=["POST"])
    @auth.login_required
    @auth.permission_required('diario.operar')
    def diario_foto_upload(id_):
        from services.fotos_diarios import anexar_lote
        from formularios import validar_operacao
        import sqlite3
        conn = _conn()
        try:
            chave = validar_operacao()
            arquivos = [arq for arq in request.files.getlist('fotos') if arq and arq.filename]
            if not arquivos or len(arquivos) > DIARIO_MAX_FOTOS:
                raise ValidationError(f'Selecione de 1 a {DIARIO_MAX_FOTOS} fotos por envio.')
            imagens = []
            for arq in arquivos:
                ext = os.path.splitext(arq.filename)[1].lower()
                if ext not in _FOTO_EXTS:
                    raise ValidationError('Formato não aceito. Use JPEG, PNG ou WebP.')
                imagens.append((arq.read(DIARIO_FOTO_MAX_BYTES + 1),ext))
            ids = anexar_lote(conn,id_,imagens,request.form.get('categoria','Outros'),
                request.form.get('legenda',''),session.get('username',''),_uploads_dir(),
                versao=request.form.get('versao',''),chave=chave)
            flash(f'Envio confirmado: {len(ids)} foto(s). Reenvios do mesmo formulário não duplicam as imagens.','success')
        except ValidationError as error:
            flash(f'{error} Nenhuma nova foto foi anexada neste envio. Confira o diário e selecione as fotos novamente.','error')
        except (OSError,sqlite3.Error):
            flash('Não foi possível concluir o armazenamento das fotos. Nenhuma nova foto foi anexada. Confira o diário antes de tentar novamente.','error')
        finally:
            conn.close()
        return redirect(url_for('diario_detalhe',id_=id_))

    @app.route("/diarios/foto/<path:nome>")
    @auth.login_required
    @auth.permission_required('diario.ver')
    def diario_foto(nome):
        from flask import abort
        from services.fotos_diarios import arquivo_referenciado, caminho_foto
        conn = _conn()
        try:
            try:
                caminho_foto(_uploads_dir(),nome)
            except ValidationError:
                abort(404)
            if not arquivo_referenciado(conn,nome):
                abort(404)
        finally:
            conn.close()
        return send_from_directory(_uploads_dir(), nome)

    @app.route("/diarios/foto/<int:foto_id>/excluir", methods=["GET", "POST"])
    @auth.login_required
    @auth.permission_required('diario.operar')
    def excluir_diario_foto(foto_id):
        from formularios import validar_operacao
        from services.fotos_diarios import caminho_foto
        conn = _conn()
        try:
            if request.method == 'POST':
                try:
                    resultado = db.delete_diario_foto(conn, foto_id,
                        versao=request.form.get('versao',''), chave=validar_operacao(),
                        quem=session.get('username',''))
                    if resultado:
                        if resultado.get('repetida'):
                            flash('Esta remoção já foi processada. Nenhuma nova alteração foi feita.','success')
                        elif resultado['preservar_arquivo']:
                            flash('Foto removida deste diário. O arquivo foi preservado por estar vinculado a outro registro ou ao histórico.','success')
                        else:
                            try:
                                caminho_foto(_uploads_dir(),resultado['arquivo']).unlink(missing_ok=True)
                            except (OSError,ValidationError):
                                flash('Foto removida do diário, mas a limpeza do arquivo no armazenamento não foi concluída.','warning')
                            else:
                                flash('Foto removida.','success')
                        return redirect(url_for('diario_detalhe',id_=resultado['diario_id']))
                except ValidationError as error:
                    flash(str(error),'error')
            foto = conn.execute('''SELECT f.*,d.numero,d.data,d.versao,o.nome AS obra_nome
                FROM diario_fotos f JOIN diarios d ON d.id=f.diario_id
                JOIN obras o ON o.id=d.obra_id WHERE f.id=?''',(foto_id,)).fetchone()
            if not foto:
                flash('Foto não encontrada.','warning')
                return redirect(url_for('diarios'))
            return render_template('diario_foto_excluir.html',foto=dict(foto),
                versao=request.form.get('versao','') if request.method=='POST' else foto['versao'])
        finally:
            conn.close()

    # ── SAÍDAS: PDF + PENDÊNCIAS ─────────────────────────────────
    @app.route("/diarios/<int:id_>/pdf")
    @auth.login_required
    @auth.permission_required('diario.ver')
    def diario_pdf(id_):
        conn = _conn()
        d = db.get_diario(conn, id_)
        conn.close()
        if not d:
            flash("Diário não encontrado.", "warning")
            return redirect(url_for("diarios"))
        from pdf_nf import build_diario_pdf
        from services.fotos_diarios import caminho_foto
        fotos = []
        for foto in d['fotos']:
            try:
                caminho = str(caminho_foto(_uploads_dir(),foto['arquivo']))
            except ValidationError:
                caminho = None
            fotos.append((caminho,foto['legenda'] or foto['categoria']))
        pdf = build_diario_pdf(d, fotos)
        return _pdf_response(f"diario_{d.get('numero', id_)}.pdf", pdf)

    @app.route("/diarios/pendencias")
    @auth.login_required
    @auth.permission_required('diario.ver')
    def diario_pendencias():
        conn = _conn()
        obra_id = request.args.get("obra", type=int)
        items = db.get_pendencias_abertas(conn, obra_id=obra_id)
        obras = db.get_obras(conn)
        conn.close()
        return render_template("diario_pendencias.html", items=items, obras=obras,
                               obra_sel=obra_id)
