"""routes.core. dashboard, relatórios (rotas gerais)."""
from flask import render_template
from services.visibilidade_financeira import para_perfil

import database as db
import auth
from helpers import _conn


def register(app):
    @app.route("/")
    @auth.login_required
    def dashboard():
        from services.dashboard import montar
        conn = _conn()
        try:
            painel = montar(conn, auth.can)
        finally:
            conn.close()
        return render_template("dashboard.html", painel=painel)

    @app.route("/relatorios")
    @auth.login_required
    @auth.permission_required('relatorios.ver')
    def relatorios():
        from services.relatorios import preparar_movimento, preparar_kit
        conn = _conn()
        try:
            docs = db.get_documentos_retirada(conn, limit=50)
            rels = [preparar_kit(r) for r in db.get_relatorios_kit(conn, limit=50)]
            movs = [preparar_movimento(para_perfil(m, auth.can('estoque.financeiro'))) for m in db.get_estoque_movimentos(conn, limit=50)]
        finally:
            conn.close()
        return render_template("relatorios.html", docs=docs, rels=rels, movs=movs)
