"""routes.epi — Ficha de entrega de EPI por funcionário (NR-6).

As entregas são as saídas de estoque de itens marcados como EPI (registradas com
funcionario_id + CA). Aqui só leitura/consulta da ficha. Somente leitura.
"""
from flask import flash, redirect, render_template, url_for

import database as db
import auth
from helpers import _conn, _hoje, _not_found, _pdf_response
from pdf_nf import build_nf_pdf


def register(app):

    @app.route("/epi")
    @auth.login_required
    @auth.view_required('estoque')
    def epi_ficha_lista():
        conn = _conn()
        funcionarios = db.get_funcionarios_com_epi(conn)
        conn.close()
        return render_template("epi_ficha_lista.html", funcionarios=funcionarios)

    @app.route("/epi/ficha/<int:funcionario_id>")
    @auth.login_required
    @auth.view_required('estoque')
    def epi_ficha(funcionario_id):
        conn = _conn()
        func = db.get_funcionario_retido(conn, funcionario_id)
        if not func:
            return _not_found("Funcionário não encontrado.", "epi_ficha_lista", conn)
        entregas = db.get_epi_entregas(conn, funcionario_id)
        conn.close()
        return render_template("epi_ficha.html", func=func, entregas=entregas)

    @app.route("/epi/ficha/<int:funcionario_id>/pdf")
    @auth.login_required
    @auth.view_required('estoque')
    def epi_ficha_pdf(funcionario_id):
        conn = _conn()
        func = db.get_funcionario_retido(conn, funcionario_id)
        if not func:
            conn.close()
            flash("Funcionário não encontrado.", "warning")
            return redirect(url_for("epi_ficha_lista"))
        entregas = db.get_epi_entregas(conn, funcionario_id)
        conn.close()
        linhas = [
            ((e.get("timestamp") or "")[:10],
             e.get("produto", ""),
             e.get("ca") or "—",
             f"{float(e.get('quantidade') or 0):g} {e.get('unidade') or ''}".strip(),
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
                         (f"Desligado — histórico retido até {func.get('reter_ate')}"
                          if func.get("excluido_em") else "")],
            colunas=["Data", "EPI", "CA", "Qtd", "Entregue por"],
            linhas=linhas,
            col_widths_mm=[22, 70, 30, 24, 34],
            rodape="Declaro ter recebido os EPIs acima, gratuitamente, e me comprometo a usá-los "
                   "conforme orientação (NR-6).",
            assinaturas=["Assinatura do funcionário", "Responsável pela entrega"],
        )
        return _pdf_response(f"ficha_epi_funcionario_{funcionario_id}.pdf", pdf)
