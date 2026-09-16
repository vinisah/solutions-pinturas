"""routes.api — endpoints JSON (/api/*).

Convenção de respostas (ver docs/API.md):
- Sucesso de LISTA  → array JSON puro: [ {...}, ... ]
- Sucesso de OBJETO → objeto JSON: { ... }  (ex.: search/notificações usam envelope
  com chave própria: {"results":[...]}, {"notificacoes":[...]})
- ERRO → sempre { "error": "<mensagem>" } + status HTTP adequado (400/403/404).
Os formatos de sucesso são estáveis (consumidos pelo frontend) — não alterar sem
atualizar os consumidores em static/js/base.js e templates.
"""
import datetime
from flask import jsonify, request, session

import database as db
import auth
from helpers import _conn


def _api_error(msg, code=400):
    """Resposta de erro padronizada da API."""
    return jsonify({"error": msg}), code


# ── Notificações: blocos declarativos perm→builder (SEC-14) ─────────────
# Cada bloco roda só se o usuário tem a perm do seu domínio. Estrutura declarativa:
# adicionar um bloco novo OBRIGA declarar a perm aqui (fail-closed) — não dá pra
# esquecer um `if _has_perm` solto e revazar dados de outro domínio.
def _notif_estoque(conn):
    out = []
    for row in conn.execute(
        "SELECT produto FROM estoque "
        "WHERE CAST(quantidade AS REAL) <= CAST(estoque_min AS REAL) "
        "AND CAST(estoque_min AS REAL) > 0"
    ).fetchall():
        out.append({"tipo": "critico", "msg": f"Estoque crítico: {row['produto']}",
                    "icon": "fa-box", "color": "red"})
    return out

def _notif_obras(conn):
    out = []
    hoje = datetime.date.today().isoformat()
    prox = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()
    for row in conn.execute(
        "SELECT nome, data_fim FROM obras "
        "WHERE status='Em Andamento' AND data_fim BETWEEN ? AND ? LIMIT 5", (hoje, prox)
    ).fetchall():
        out.append({"tipo": "aviso", "msg": f"Obra '{row['nome']}' vence em {row['data_fim']}",
                    "icon": "fa-hard-hat", "color": "yellow"})
    return out

def _notif_manutencoes(conn):
    out = []
    limite = (datetime.date.today() - datetime.timedelta(days=15)).isoformat()
    for row in conn.execute(
        "SELECT ferramenta_label, data_entrada FROM manutencoes "
        "WHERE status='Em Manutenção' AND date(data_entrada) < date(?) "
        "ORDER BY data_entrada LIMIT 5", (limite,)
    ).fetchall():
        try:
            entrada = datetime.date.fromisoformat((row["data_entrada"] or "")[:10])
            dias = max(0, (datetime.date.today() - entrada).days)
        except (TypeError, ValueError):
            dias = "+15"
        out.append({
            "tipo": "critico",
            "msg": f"{row['ferramenta_label']} em manutenção há {dias} dias",
            "icon": "fa-screwdriver-wrench", "color": "red",
        })
    return out

_NOTIF_BLOCOS = [
    ("estoque",       _notif_estoque),
    ("obras",         _notif_obras),
    ("ferramentas",   _notif_manutencoes),
]


def register(app):

    @app.route("/api/ping", methods=["POST"])
    @auth.login_required
    def api_ping():
        """Heartbeat de presença online. Chamado pelo JS a cada 60s.
        Atualiza last_seen da sessão atual em user_sessions.
        """
        token = session.get('session_token', '')
        if token:
            conn = _conn()
            try:
                db.update_session_heartbeat(conn, token)
            finally:
                conn.close()
        return jsonify({"ok": True})

    @app.route("/api/ferramentas")
    @auth.login_required
    @auth.perm_required('ferramentas')
    def api_ferramentas():
        conn = _conn()
        limit = request.args.get("limit", 500, type=int)
        rows = db.get_ferramentas(conn, limit=max(1, limit))
        conn.close()
        return jsonify(rows)

    @app.route("/api/estoque")
    @auth.login_required
    @auth.perm_required('estoque')
    def api_estoque():
        conn = _conn()
        limit = request.args.get("limit", 500, type=int)
        rows = db.get_estoque(conn, limit=max(1, limit))
        conn.close()
        return jsonify(rows)

    @app.route("/api/search")
    @auth.login_required
    def api_search():
        q = request.args.get("q", "").strip()
        if not q or len(q) < 2:
            return jsonify({"results": [], "query": q, "total": 0})
        limit = request.args.get("limit", 20, type=int)
        # Permissão vira filtro de SQL, não pós-processamento: o LIMIT passa a
        # ser gasto só com o que o usuário pode ver. O mapa tipo→perm vem do
        # _BUSCA_FONTES (database.py) — entidade nova sem perm declarada não
        # existe, então não há como vazar domínio por esquecimento aqui.
        perms = session.get('permissions', {}) or {}
        if session.get('role') == 'admin':
            tipos = list(db.BUSCA_PERM_POR_TIPO)
        else:
            tipos = [t for t, perm in db.BUSCA_PERM_POR_TIPO.items()
                     if perms.get(perm, False)]
        conn = _conn()
        try:
            paged = db.search_paged(conn, q, limit=limit, tipos=tipos)
        finally:
            conn.close()
        return jsonify({"results": paged["results"], "query": q,
                        "total": paged["total"],
                        "correcao": paged.get("correcao")})

    @app.route("/api/notificacoes")
    @auth.login_required
    def api_notificacoes():
        notifs = []
        conn = _conn()
        try:
            # SEC-14: roda só os blocos cuja perm o usuário tem (admin: bypass via
            # _has_perm). Mapa em _NOTIF_BLOCOS — fail-closed por construção.
            for perm, builder in _NOTIF_BLOCOS:
                if auth._has_perm(perm):
                    notifs.extend(builder(conn))
        finally:
            conn.close()
        return jsonify({"notificacoes": notifs, "total": len(notifs)})

    @app.route("/api/dashboard/movs-por-mes")
    @auth.login_required
    @auth.perm_required('movimentacoes')  # SEC-14: dados de movimentações exigem a perm
    def api_movs_por_mes():
        year = request.args.get("year", datetime.date.today().year, type=int)
        conn = _conn()
        data = db.get_movimentacoes_por_mes(conn, year)
        conn.close()
        return jsonify(data)

    @app.route("/api/ferramenta/<int:id_>/historico")
    @auth.login_required
    @auth.perm_required('ferramentas')
    def api_ferramenta_historico(id_):
        conn = _conn()
        historico = db.get_ferramenta_historico(conn, id_, 30)
        conn.close()
        return jsonify(historico)

    @app.route("/api/estoque/<int:id_>/historico")
    @auth.login_required
    @auth.perm_required('estoque')
    def api_estoque_historico(id_):
        conn = _conn()
        historico = db.get_estoque_movimentos_item(conn, id_, 50)
        conn.close()
        return jsonify(historico)

    @app.route("/api/ferramenta/<int:id_>/local")
    @auth.login_required
    @auth.perm_required('ferramentas')
    def api_ferramenta_local(id_):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, id_)
        conn.close()
        if not ferramenta:
            return _api_error("Ferramenta não encontrada.", 404)
        return jsonify({"local":  ferramenta.get("local", "Depósito"),
                        "status": ferramenta.get("status", "")})
