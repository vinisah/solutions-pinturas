"""routes.api. endpoints JSON (/api/*).

Convenção de respostas (ver docs/API.md):
- Sucesso de LISTA  → array JSON puro: [ {...}, ... ]
- Sucesso de OBJETO → objeto JSON: { ... }  (ex.: search/notificações usam envelope
  com chave própria: {"results":[...]}, {"notificacoes":[...]})
- ERRO → sempre { "error": "<mensagem>" } + status HTTP adequado (400/403/404).
Os formatos de sucesso são estáveis (consumidos pelo frontend). não alterar sem
atualizar os consumidores em static/js/base.js e templates.
"""
from brasil import agora_br, hoje_br, data_br
import datetime
from flask import jsonify, request, session

import database as db
import auth
from services.visibilidade_financeira import para_perfil
from helpers import _conn


def _api_error(msg, code=400):
    """Resposta de erro padronizada da API."""
    return jsonify({"error": msg}), code


# ── Notificações: blocos declarativos perm→builder (SEC-14) ─────────────
# Cada bloco roda só se o usuário tem a perm do seu domínio. Estrutura declarativa:
# adicionar um bloco novo OBRIGA declarar a perm aqui (fail-closed). não dá pra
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
    hoje = hoje_br().isoformat()
    prox = (hoje_br() + datetime.timedelta(days=7)).isoformat()
    for row in conn.execute(
        "SELECT nome, data_fim FROM obras "
        "WHERE status='Em Andamento' AND data_fim BETWEEN ? AND ? LIMIT 5", (hoje, prox)
    ).fetchall():
        out.append({"tipo": "aviso", "msg": f"Obra '{row['nome']}' vence em {data_br(row['data_fim'])}",
                    "icon": "fa-hard-hat", "color": "yellow"})
    return out

def _notif_manutencoes(conn):
    out = []
    limite = (hoje_br() - datetime.timedelta(days=15)).isoformat()
    for row in conn.execute(
        "SELECT ferramenta_label, data_entrada FROM manutencoes "
        "WHERE status='Em Manutenção' AND date(data_entrada) < date(?) "
        "ORDER BY data_entrada LIMIT 5", (limite,)
    ).fetchall():
        try:
            entrada = datetime.date.fromisoformat((row["data_entrada"] or "")[:10])
            dias = max(0, (hoje_br() - entrada).days)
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
    ("manutencoes",   _notif_manutencoes),
]


def register(app):

    @app.route("/api/ping", methods=["POST"])
    @auth.login_required
    def api_ping():
        """Heartbeat de presença online. Chamado pelo JS a cada 60s.
        Atualiza last_seen da sessão atual em user_sessions.
        """
        # login_required já valida e registra a atividade desta requisição.
        return jsonify({"ok": True})

    @app.route("/api/ferramentas")
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
    def api_ferramentas():
        conn = _conn()
        limit = request.args.get("limit", 500, type=int)
        rows = db.get_ferramentas(conn, limit=max(1, limit))
        conn.close()
        return jsonify(rows)

    @app.route("/api/estoque")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def api_estoque():
        conn = _conn()
        limit = request.args.get("limit", 500, type=int)
        rows = [para_perfil(r, auth.can('estoque.financeiro'))
                for r in db.get_estoque(conn, limit=max(1, limit))]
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
        # _BUSCA_FONTES (database.py). entidade nova sem perm declarada não
        # existe, então não há como vazar domínio por esquecimento aqui.
        tipos = [t for t, perm in db.BUSCA_PERM_POR_TIPO.items() if auth.can(perm + '.ver')]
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
            # _has_perm). Mapa em _NOTIF_BLOCOS. fail-closed por construção.
            for perm, builder in _NOTIF_BLOCOS:
                if auth.can(perm + '.ver'):
                    notifs.extend(builder(conn))
        finally:
            conn.close()
        return jsonify({"notificacoes": notifs, "total": len(notifs)})

    @app.route("/api/dashboard/movs-por-mes")
    @auth.login_required
    @auth.permission_required('movimentacoes.ver')
    def api_movs_por_mes():
        from services.estatisticas import movimentacoes_mensais
        raw_year = request.args.get('year', str(hoje_br().year))
        if not raw_year.isascii() or not raw_year.isdecimal() or len(raw_year) > 4 or not 1 <= int(raw_year) <= 9999:
            return jsonify({'error': 'Informe um ano válido.'}), 400
        year = int(raw_year)
        conn = _conn()
        try:
            data, sem_data = movimentacoes_mensais(conn, year)
        finally:
            conn.close()
        resposta = jsonify(data)
        resposta.headers['X-Retornos-Sem-Data'] = str(sem_data)
        return resposta

    @app.route("/api/ferramenta/<int:id_>/historico")
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
    def api_ferramenta_historico(id_):
        conn = _conn()
        historico = db.get_ferramenta_historico(conn, id_, 30)
        conn.close()
        return jsonify(historico)

    @app.route("/api/estoque/<int:id_>/historico")
    @auth.login_required
    @auth.permission_required('estoque.ver')
    def api_estoque_historico(id_):
        conn = _conn()
        historico = [para_perfil(r, auth.can('estoque.financeiro'))
                     for r in db.get_estoque_movimentos_item(conn, id_, 50)]
        conn.close()
        return jsonify(historico)

    @app.route("/api/ferramenta/<int:id_>/local")
    @auth.login_required
    @auth.permission_required('ferramentas.ver')
    def api_ferramenta_local(id_):
        conn = _conn()
        ferramenta = db.get_ferramenta(conn, id_)
        conn.close()
        if not ferramenta:
            return _api_error("Ferramenta não encontrada.", 404)
        return jsonify({"local":  ferramenta.get("local", "Depósito"),
                        "status": ferramenta.get("status", "")})
