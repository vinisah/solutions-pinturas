"""Solutions Pinturas — Flask app factory.

Após Fase 5, app.py contém apenas:
- Configuração Flask (SECRET_KEY, session, ProxyFix)
- Middleware (CSRF, security headers, context processor)
- Error handlers (404, 500, DomainError)
- Registro de routes/ modules
- Entry point (__main__)

Lógica de domínio em:
- routes/    — rotas Flask agrupadas por domínio
- helpers.py — helpers compartilhados (_conn, _csv_response, etc)
- db/        — submódulos por domínio (re-imports de database.py)
- database.py — DDL + queries (mantido como fonte canônica)
- rate_limiter.py — RateLimiter persistente SQLite
- constants.py    — MAX_*, PedidoItemStatus, REGISTRO_MAX_TENTATIVAS
- exceptions.py   — DomainError, NotFoundError, ValidationError
- auth.py    — login_required, admin_required, do_login, etc.
"""
import sys, os, datetime, secrets, stat
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from flask import (Flask, render_template, request, redirect,
                   url_for, flash, session, g)
from werkzeug.middleware.proxy_fix import ProxyFix
from urllib.parse import urlparse

import database as db
import auth
import permissoes
from constants import MAX_UPLOAD_BYTES
from exceptions import DomainError, NotFoundError, ValidationError
from rate_limiter import RateLimiter
import routes as routes_pkg
from runtime_config import APP_NAME, HOST, PORT, INSTANCE_ID, SESSION_COOKIE_NAME
from brasil import data_hora_br, numero_br
from formularios import token_operacao

app  = Flask(__name__)
app.config['SESSION_COOKIE_NAME'] = SESSION_COOKIE_NAME
app.jinja_env.filters['data_hora_br'] = data_hora_br
app.jinja_env.filters['numero_br'] = numero_br


@app.get('/_health')
def installation_health():
    """Identifica esta instalação para o iniciador, sem expor caminhos ou dados."""
    return {'application': APP_NAME, 'instance': INSTANCE_ID}


# ═══ SECRET KEY ════════════════════════════════════════════════════
# Ordem: env var → arquivo persistido → gerar novo.
# Nunca cai em string hardcoded.
def _load_or_create_secret() -> bytes:
    env = os.environ.get('SECRET_KEY', '').strip()
    if env:
        return env.encode() if isinstance(env, str) else env
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.secret_key')
    if os.path.exists(path):
        with open(path, 'rb') as f:
            data = f.read().strip()
        if len(data) >= 32:
            return data
    new_secret = secrets.token_bytes(64)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        try:
            flags |= os.O_BINARY
        except AttributeError:
            pass
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(new_secret)
        if hasattr(os, 'chmod'):
            try: os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
            except OSError: pass
    except OSError as e:
        import logging
        logging.warning("Nao foi possivel persistir .secret_key (%s). "
                        "Sessoes nao sobreviverao a restart.", e)
    return new_secret


_secret = _load_or_create_secret()
app.config['SECRET_KEY']                 = _secret
app.secret_key                           = _secret
app.permanent_session_lifetime           = datetime.timedelta(hours=8)
app.config['SESSION_COOKIE_HTTPONLY']    = True
app.config['SESSION_COOKIE_SAMESITE']    = 'Lax'
# SEC-12: cookie de sessão Secure em produção (HTTPS) ou quando FLASK_FORCE_HTTPS.
# Em dev local (HTTP, sem essas flags) fica False para o login funcionar.
app.config['SESSION_COOKIE_SECURE']      = (
    os.environ.get('FLASK_FORCE_HTTPS', '').lower() in ('1', 'true', 'yes')
    or os.environ.get('FLASK_ENV', '').lower() == 'production'
)
app.config['MAX_CONTENT_LENGTH']         = MAX_UPLOAD_BYTES
# Cache de estáticos (css/js/img/fontes) por 1 ano — menos refetch no navegador.
app.config['SEND_FILE_MAX_AGE_DEFAULT']  = 31536000

_is_prod = os.environ.get('FLASK_ENV', '').lower() == 'production'
app.config['TEMPLATES_AUTO_RELOAD'] = not _is_prod
app.jinja_env.auto_reload           = not _is_prod

# ProxyFix: corrige X-Forwarded-For confiando em 1 proxy reverso.
if os.environ.get('BEHIND_PROXY', '').lower() in ('1', 'true', 'yes'):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


# ═══ DB BOOTSTRAP ══════════════════════════════════════════════════
# Garante schema + tabelas auxiliares (incluindo rate_limit_attempts).
db.init_db(seed=False)


# ═══ MIDDLEWARE ════════════════════════════════════════════════════
@app.teardown_appcontext
def _close_orphan_conn(_error):
    """Safety net: fecha toda conn aberta via _conn() que não foi fechada
    (ex.: caminho de exceção). close() do sqlite é idempotente — fechar de
    novo o que o handler já fechou é inofensivo."""
    for conn in (g.pop('_conns', None) or []):
        try: conn.close()
        except Exception: pass
    legacy = g.pop('db_conn', None)
    if legacy is not None:
        try: legacy.close()
        except Exception: pass


_FORCE_HTTPS = os.environ.get('BEHIND_PROXY', '').lower() in ('1', 'true', 'yes')

@app.before_request
def _force_https():
    """Atrás de proxy (PA), redireciona http→https. Defesa extra além do
    'Force HTTPS' do painel. Só age quando BEHIND_PROXY está ligado."""
    if _FORCE_HTTPS and not request.is_secure:
        if request.method == "GET":
            url = request.url.replace("http://", "https://", 1)
            return redirect(url, code=301)
        # POST/PUT/etc em HTTP puro tráfegam credenciais/CSRF em claro — rejeita
        # (não processa) em vez de deixar passar.
        return ("Requisição rejeitada: use HTTPS.", 400)


@app.before_request
def _setup_request():
    g.csp_nonce = secrets.token_urlsafe(16)


# Manutenção periódica (sem cron externo). A cada 200 requests, poda as tabelas
# que só crescem — senão viram scan cada vez mais lento e disco desperdiçado:
#   • user_sessions      → sessões inativas além do timeout (8h)
#   • rate_limit_attempts→ tentativas de rate limit antigas (RateLimiter.cleanup)
#   • login_attempts     → tentativas de login antigas (lockout é de 30min)
# access_log NÃO é podado aqui: é trilha de auditoria (retenção é decisão de negócio).
_cleanup_counter = [0]
@app.before_request
def _periodic_maintenance():
    _cleanup_counter[0] += 1
    if _cleanup_counter[0] % 200 == 0:
        conn = db.get_conn()
        try:
            # SEC-18: janela alinhada ao timeout de sessão (8h). Antes 60min
            # revogava cedo demais, dependendo do heartbeat JS a cada 60s.
            db.cleanup_stale_sessions(conn, minutes=8 * 60)
            RateLimiter.cleanup(conn)                 # > 7 dias (default)
            db.prune_login_attempts(conn, days=7)
        except Exception:
            # Best-effort (não bloqueia o request), mas registra: se a poda falhar
            # sempre, as tabelas crescem sem teto e o login degrada em silêncio.
            import logging
            logging.warning("Manutenção periódica falhou", exc_info=True)
        finally:
            conn.close()


@app.before_request
def csrf_protect():
    """Verifica CSRF token em todos os POST (incluindo login)."""
    if request.method == "POST" and request.endpoint not in ('static',):
        if not auth.verify_csrf():
            flash("Token de segurança inválido. Tente novamente.", "error")
            return redirect(url_for('dashboard'))


@app.after_request
def add_security_headers(response):
    """Adiciona headers HTTP de segurança em todas as respostas."""
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options']        = 'SAMEORIGIN'
    response.headers['Referrer-Policy']        = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy']     = 'geolocation=(), microphone=(), camera=()'
    nonce = getattr(g, 'csp_nonce', '')
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}' https://cdnjs.cloudflare.com; "
        "script-src-attr 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
        "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com data:; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'self'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    if request.is_secure:
        response.headers['Strict-Transport-Security'] = 'max-age=15552000; includeSubDomains'
    # Cache agressivo só para estáticos (css/js/img/fontes) — acelera revisitas.
    if request.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'public, max-age=31536000'
    return response


@app.context_processor
def inject_globals():
    return {
        'app_name': APP_NAME,
        'can': auth.can,
        'can_route': auth.can_route,
        'permissoes_catalogo': permissoes.MODULOS,
        'permissoes_rotulos': permissoes.ROTULOS,
        'permissoes_do_usuario': permissoes.resumo_formulario,
        'permissoes_dependencias': {p: sorted(permissoes.normalizar([p]) - {p}) for p in permissoes.TODAS},
        'pode_operar': auth.pode_operar,
        'pode_comprovante': auth.pode_comprovante,
        'operacao_token': token_operacao(),
        'current_user': {
            'id':          session.get('user_id'),
            'nome':        session.get('nome', ''),
            'username':    session.get('username', ''),
            'role':        session.get('role', ''),
            'permissions': session.get('permissions', {}),
            'funcionario_id': session.get('funcionario_id'),
        },
        'csrf_token': auth.get_csrf_token(),
        'csp_nonce':  g.csp_nonce,
        # Versão dos assets = mtime do base.css. Muda quando o CSS muda, então o
        # navegador re-baixa (senão o cache de 1 ano segura o CSS velho e as telas
        # novas quebram para quem já usou o site).
        'asset_v':    _asset_version(),
    }


def _asset_version():
    # Máximo entre css e js: mudar QUALQUER um dos dois invalida o cache. Antes
    # só o mtime do base.css contava, então mudança só no base.js não chegava ao
    # navegador (cache de 1 ano segurava o JS velho e as telas novas quebravam).
    try:
        paths = (os.path.join(app.static_folder, "css", "base.css"),
                 os.path.join(app.static_folder, "css", "design.css"),
                 os.path.join(app.static_folder, "js", "base.js"),
                 os.path.join(app.static_folder, "css", "permissoes.css"),
                 os.path.join(app.static_folder, "js", "permissoes.js"),
                 os.path.join(app.static_folder, "css", "epi.css"),
                 os.path.join(app.static_folder, "js", "epi.js"),
                 os.path.join(app.static_folder, "css", "estoque-cadastro.css"),
                 os.path.join(app.static_folder, "js", "estoque-cadastro.js"),
                 os.path.join(app.static_folder, "css", "dashboard.css"),
                 os.path.join(app.static_folder, "css", "interface.css"),
                 os.path.join(app.static_folder, "js", "interface.js"),
                 os.path.join(app.static_folder, "css", "icones.css"),
                 os.path.join(app.static_folder, "css", "visual.css"),
                 os.path.join(app.static_folder, "js", "visual.js"))
        return str(int(max(os.path.getmtime(p) for p in paths)))
    except OSError:
        return "1"


@app.template_filter('brl')
def _brl_filter(v):
    """Formata moeda no padrão brasileiro nas telas (R$ 1.234,56) — mesmo do PDF."""
    from helpers import _brl
    return _brl(v)


@app.template_filter('data_br')
def _data_br_filter(v):
    """Formata data ISO como dd/mm/aaaa nas telas — mesmo padrão do PDF."""
    from helpers import _data_br
    return _data_br(v)


# ═══ ERROR HANDLERS ════════════════════════════════════════════════
@app.errorhandler(404)
def page_not_found(_e):
    return render_template("404.html"), 404


@app.errorhandler(500)
def internal_server_error(_e):
    import logging
    logging.exception("Erro interno 500")
    return render_template("500.html"), 500


@app.errorhandler(413)
def payload_too_large(_e):
    """Envio maior que MAX_CONTENT_LENGTH → mensagem amigável em vez de erro cru.
    Caso típico: várias fotos do Diário de uma vez estourando o limite total."""
    flash("Envio muito grande. Anexe menos fotos por vez (ex.: 3 a 4) e tente de novo.",
          "error")
    ref = request.referrer or ""
    parsed = urlparse(ref)
    if ref and not parsed.netloc and not parsed.scheme:
        return redirect(ref)
    return redirect(url_for('dashboard'))


@app.errorhandler(NotFoundError)
def domain_not_found(e):
    """Recurso de domínio não encontrado → 404 + flash."""
    flash(str(e), "warning")
    return redirect(url_for('dashboard'))


@app.errorhandler(ValidationError)
def domain_validation(e):
    """Validação de domínio falhou → flash error + dashboard ou referrer."""
    flash(str(e), "error")
    ref = request.referrer or ""
    parsed = urlparse(ref)
    if ref and not parsed.netloc and not parsed.scheme:
        return redirect(ref)
    return redirect(url_for('dashboard'))


@app.errorhandler(DomainError)
def domain_error(e):
    """Fallback para erros de domínio não específicos."""
    flash(str(e), "error")
    return redirect(url_for('dashboard'))


# ═══ ROTAS — registra todos os módulos em routes/ ══════════════════
routes_pkg.register_all(app)


# ═══ ENTRY POINT ═══════════════════════════════════════════════════
if __name__ == "__main__":
    db.init_db(seed=not os.path.exists("data.db"))
    print("=" * 55)
    print("  SOLUTIONS PINTURAS | Sistema de Logística v3")
    print("  Banco: SQLite local (data.db)")
    print(f"  Acesse: http://localhost:{PORT}")
    print("  Login: admin  [senha nas configurações do sistema]")
    print("=" * 55)
    app.run(host=HOST, port=PORT, debug=False)
