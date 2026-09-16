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
        # Custos e ranking identificam máquinas específicas: não podem vazar
        # para perfis sem permissão do módulo de ferramentas.
        manutencao_stats = (
            db.get_dashboard_manutencao(conn)
            if auth._has_perm('ferramentas') else None
        )
        obras_recentes = [dict(r) for r in conn.execute(
            "SELECT * FROM obras ORDER BY data_inicio DESC LIMIT 5"
        ).fetchall()]
        movs_recentes = [dict(r) for r in conn.execute(
            # Corrigida fora: engano corrigido não aparece na atividade recente.
            "SELECT * FROM movimentacoes WHERE status != 'Corrigida' ORDER BY id DESC LIMIT 5"
        ).fetchall()]
        conn.close()
        return render_template("dashboard.html", stats=stats,
                               manutencao_stats=manutencao_stats,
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
