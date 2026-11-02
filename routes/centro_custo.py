"""routes.centro_custo. Centro de custo de obras.

Mostra o material de estoque consumido por obra (saídas vinculadas a obra_id,
com custo = qtd × preço no momento da saída). Somente leitura.
"""
from flask import flash, redirect, render_template, url_for, request

import database as db
import auth
from helpers import _brl, _conn, _hoje, _pdf_response
from pdf_nf import build_nf_pdf
from brasil import data_br, numero_br
from services.custos import resumir, periodo, descricao_periodo, data_movimento, pagina_obra
from exceptions import ValidationError
from decimal import Decimal


def _filtro(obra_id=None):
    filtro_url = url_for('centro_custo_obra',obra_id=obra_id) if obra_id else url_for('centro_custo')
    try:
        inicio,fim = periodo(request.args.get('inicio',''),request.args.get('fim',''))
    except ValidationError as error:
        return None,(render_template('custo_periodo_invalido.html',erro=str(error),
            recebido_inicio=request.args.get('inicio',''),recebido_fim=request.args.get('fim',''),
            inicio='',fim='',periodo_texto='Escolha um período válido',filtro_url=filtro_url),400)
    return dict(inicio=inicio,fim=fim,periodo_texto=descricao_periodo(inicio,fim),filtro_url=filtro_url),None


def register(app):

    @app.route("/centro-custo")
    @auth.login_required
    @auth.admin_required
    def centro_custo():
        filtro,erro = _filtro()
        if erro:
            return erro
        conn = _conn()
        try:
            obras = db.get_custo_por_obra(conn,filtro['inicio'],filtro['fim'])
            total_geral = sum((o["total"] for o in obras),Decimal(0))
        finally:
            conn.close()
        return render_template("centro_custo.html", obras=obras, total_geral=total_geral, a_conferir=sum(o["a_conferir"] for o in obras), **filtro)

    @app.route("/centro-custo/<int:obra_id>")
    @auth.login_required
    @auth.admin_required
    def centro_custo_obra(obra_id):
        filtro,erro = _filtro(obra_id)
        if erro:
            return erro
        conn = _conn()
        try:
            obra = db.get_obra(conn,obra_id)
            if not obra:
                flash('Obra não encontrada.','warning')
                return redirect(url_for('centro_custo'))
            try:
                movimentos,resumo,tem_mais = pagina_obra(conn,obra_id,filtro['inicio'],filtro['fim'],request.args.get('antes'))
            except ValidationError as error:
                flash(str(error),'error')
                return redirect(url_for('centro_custo_obra',obra_id=obra_id,inicio=filtro['inicio'],fim=filtro['fim']))
            return render_template('centro_custo_obra.html',obra=obra,movimentos=movimentos,
                total=resumo['total'],a_conferir=resumo['a_conferir'],n_movimentos=resumo['n_movimentos'],
                tem_mais=tem_mais,**filtro)
        finally:
            conn.close()

    @app.route("/centro-custo/<int:obra_id>/pdf")
    @auth.login_required
    @auth.admin_required
    def centro_custo_obra_pdf(obra_id):
        filtro,erro = _filtro(obra_id)
        if erro:
            return erro
        conn = _conn()
        try:
            obra = db.get_obra(conn,obra_id)
            if not obra:
                flash('Obra não encontrada.','warning')
                return redirect(url_for('centro_custo'))
            movimentos = db.get_custo_obra(conn,obra_id,filtro['inicio'],filtro['fim'])
        finally:
            conn.close()
        resumo = resumir(movimentos)
        total = resumo["total"]
        linhas = [
            (data_br(data_movimento(m.get('timestamp'))) or 'A conferir',
             (m.get("produto") or "Produto não informado") + (" [A conferir]" if m["custo_a_conferir"] else ""),
             f"{numero_br(m['quantidade_numero']) if m['quantidade_numero'] is not None else 'A conferir'} {m['unidade']}".strip(),
             _brl(m["valor_unit_numero"]) if m["valor_unit_numero"] is not None else "A conferir",
             _brl(m["valor_total_numero"]) if m["valor_total_numero"] is not None else "A conferir")
            for m in movimentos
        ]
        pdf = build_nf_pdf(
            titulo="Nota de Saída de Material",
            numero=f"OBRA-{obra_id}",
            data=_hoje(),
            dest_titulo="OBRA (CENTRO DE CUSTO)",
            dest_linhas=[obra.get("nome", ""), obra.get("endereco") or "",
                         f"Status: {obra.get('status', '')}", filtro["periodo_texto"]],
            colunas=["Data", "Material", "Qtd", "Valor unit. (R$)", "Valor total (R$)"],
            linhas=linhas,
            total=("Subtotal conferível" if resumo["a_conferir"] else "Total das saídas", _brl(total)),
            col_widths_mm=[22, 78, 26, 27, 27],
            rodape=(f"{resumo['a_conferir']} lançamento(s) a conferir, fora do subtotal. " if resumo["a_conferir"] else "") + ("Registros sem data válida fora do período. " if filtro["inicio"] or filtro["fim"] else "") + "Saídas registradas, sem descontar devoluções. Documento interno; não é documento fiscal.",
            assinaturas=["Responsável pela obra", "Almoxarife"],
        )
        return _pdf_response(f"saida_material_obra_{obra_id}.pdf", pdf)
