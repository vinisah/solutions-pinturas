"""routes.core — dashboard, relatórios (rotas gerais)."""
import datetime
from flask import render_template

import database as db
import auth
from helpers import _conn


def register(app):
    @app.route("/")
    @auth.login_required
    def dashboard():
        conn = _conn()
        stats = db.get_dashboard_stats(conn)
        obras_recentes = [dict(r) for r in conn.execute(
            "SELECT * FROM obras ORDER BY data_inicio DESC LIMIT 5"
        ).fetchall()]
        movs_recentes = [dict(r) for r in conn.execute(
            "SELECT * FROM movimentacoes ORDER BY id DESC LIMIT 5"
        ).fetchall()]
        conn.close()
        return render_template("dashboard.html", stats=stats,
                               obras_recentes=obras_recentes,
                               movs_recentes=movs_recentes,
                               now_month=datetime.date.today().month - 1,
                               now_year=datetime.date.today().year)

    @app.route("/relatorios")
    @auth.login_required
    @auth.perm_required('relatorios')
    def relatorios():
        conn = _conn()
        docs = db.get_documentos_retirada(conn, limit=50)
        rels = db.get_relatorios_kit(conn, limit=50)
        movs = db.get_estoque_movimentos(conn, limit=50)
        conn.close()
        return render_template("relatorios.html", docs=docs, rels=rels, movs=movs)
