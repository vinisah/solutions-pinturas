"""routes.centro_custo — Centro de custo de obras.

Mostra o material de estoque consumido por obra (saídas vinculadas a obra_id,
com custo = qtd × preço no momento da saída). Somente leitura.
"""
from flask import flash, redirect, render_template, url_for

import database as db
import auth
from helpers import _brl, _conn, _hoje, _not_found, _pdf_response
from pdf_nf import build_nf_pdf


def register(app):

    @app.route("/centro-custo")
    @auth.login_required
    @auth.admin_required
    def centro_custo():
        conn = _conn()
        obras = db.get_custo_por_obra(conn)
        total_geral = sum(float(o.get("total") or 0) for o in obras)
        conn.close()
        return render_template("centro_custo.html", obras=obras, total_geral=total_geral)

    @app.route("/centro-custo/<int:obra_id>")
    @auth.login_required
    @auth.admin_required
    def centro_custo_obra(obra_id):
        conn = _conn()
        obra = db.get_obra(conn, obra_id)
        if not obra:
            return _not_found("Obra não encontrada.", "centro_custo", conn)
        movimentos = db.get_custo_obra(conn, obra_id)
        total = sum(float(m.get("valor_total") or 0) for m in movimentos)
        conn.close()
        return render_template("centro_custo_obra.html", obra=obra,
                               movimentos=movimentos, total=total)

    @app.route("/centro-custo/<int:obra_id>/pdf")
    @auth.login_required
    @auth.admin_required
    def centro_custo_obra_pdf(obra_id):
        conn = _conn()
        obra = db.get_obra(conn, obra_id)
        if not obra:
            conn.close()
            flash("Obra não encontrada.", "warning")
            return redirect(url_for("centro_custo"))
        movimentos = db.get_custo_obra(conn, obra_id)
        conn.close()
        total = sum(float(m.get("valor_total") or 0) for m in movimentos)
        linhas = [
            ((m.get("timestamp") or "")[:10],
             m.get("produto", ""),
             f"{float(m.get('quantidade') or 0):g} {m.get('unidade') or ''}".strip(),
             _brl(m.get("valor_unit")),
             _brl(m.get("valor_total")))
            for m in movimentos
        ]
        pdf = build_nf_pdf(
            titulo="Nota de Saída de Material",
            numero=f"OBRA-{obra_id}",
            data=_hoje(),
            dest_titulo="OBRA (CENTRO DE CUSTO)",
            dest_linhas=[obra.get("nome", ""), obra.get("endereco") or "",
                         f"Status: {obra.get('status', '')}"],
            colunas=["Data", "Material", "Qtd", "Valor unit. (R$)", "Valor total (R$)"],
            linhas=linhas,
            total=("Total consumido", _brl(total)),
            col_widths_mm=[22, 78, 26, 27, 27],
            rodape="Documento interno de controle de custo — não é documento fiscal.",
            assinaturas=["Responsável pela obra", "Almoxarife"],
        )
        return _pdf_response(f"saida_material_obra_{obra_id}.pdf", pdf)
