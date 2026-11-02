"""
auth.py — Sistema de autenticação com segurança máxima
Solutions Pinturas - Logística v3
"""
from brasil import agora_br, hoje_br
import functools, secrets, datetime, hmac, re
from flask import session, redirect, url_for, flash, request, abort, jsonify, current_app, g
import database as db
from permissoes import concessoes, TODAS

# ── CSRF ─────────────────────────────────────────────────────────
def get_csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_hex(32)
    return session['csrf_token']

def verify_csrf():
    token  = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
    stored = session.get('csrf_token')
    if not token or not stored:
        return False
    # Comparacao constante para evitar timing leaks no token.
    return hmac.compare_digest(str(token), str(stored))

# ── VALIDAÇÃO DE SENHA ───────────────────────────────────────────
# Lista curta de senhas obvias / sequenciais. Cobrimos os casos mais usados
# em ataques de credential spray (top-10 do RockYou e similares).
_SENHAS_BLOQUEADAS = {
    "12345678", "123456789", "1234567890", "qwertyui", "qwerty123",
    "password", "password1", "abc12345", "iloveyou", "admin123",
    "12341234", "11111111", "00000000", "senha123", "solutions",
    "pinturas", "solutions123", "pintura123",
}

def check_strong_password(password):
    if not isinstance(password, str):
        return False, "Senha invalida"
    if len(password) < 10:
        return False, "Minimo de 10 caracteres"
    if len(password) > 200:
        return False, "Maximo de 200 caracteres"
    if password.lower() in _SENHAS_BLOQUEADAS:
        return False, "Senha muito comum"
    if not re.search(r"[a-z]", password):
        return False, "Inclua ao menos uma letra minuscula"
    if not re.search(r"[A-Z]", password):
        return False, "Inclua ao menos uma letra maiuscula"
    if not re.search(r"\d", password):
        return False, "Inclua ao menos um numero"
    # Sequencias monotonicas longas ('12345', 'abcdef') sao suspeitas.
    if re.search(r"(0123|1234|2345|3456|4567|5678|6789|abcd|bcde|cdef|qwer|asdf)", password.lower()):
        return False, "Evite sequencias previsiveis"
    if re.search(r"(.)\1{3,}", password):
        return False, "Evite caracteres repetidos em sequencia"
    return True, ""

# ── SESSION ───────────────────────────────────────────────────────
SESSION_TIMEOUT = 8 * 3600  # 8 horas
MAX_FAILURES    = 5          # tentativas antes de bloquear (username+IP)
MAX_IP_FAILURES = 20         # threshold anti-spray cross-account (IP sozinho)
LOCKOUT_MINUTES = 30         # minutos de bloqueio

def _check_session():
    """Verifica se a sessão é válida e não expirou.
    Também valida que session_token ainda existe em user_sessions — se admin
    revogou remotamente (ou cleanup removeu por inatividade), força logout.
    """
    # Decoradores encadeados compartilham somente a validação desta requisição.
    # Uma requisição seguinte sempre relê revogação, usuário e permissões.
    identidade = (request._get_current_object(), session.get('user_id'), session.get('session_token'), session.get('last_activity'))
    if identidade[1] is not None and identidade[2] and getattr(g, '_sessao_validada', None) == identidade:
        return True
    if 'user_id' not in session:
        return False
    last = session.get('last_activity')
    if last:
        elapsed = (agora_br() - datetime.datetime.fromisoformat(last)).total_seconds()
        if elapsed > SESSION_TIMEOUT:
            session.clear()
            return False
    # Valida token persistente: revogação remota expira a sessão imediatamente.
    token = session.get('session_token')
    if not token:
        # Fail-closed: sessão sem token persistente não pode ser revalidada
        # (estado/permissões/revogação) — força novo login em vez de confiar no cookie.
        session.clear()
        return False
    if token:
        conn = db.get_conn()
        try:
            registro = db.get_session_by_token(conn, token)
            if not registro or registro['user_id'] != session.get('user_id'):
                session.clear()
                return False
            # SEC-06: relê o estado ATUAL do usuário a cada request. Desativar,
            # rebaixar ou excluir a conta encerra a sessão e atualiza permissões
            # (antes ficavam congeladas no login por até 8h).
            user = db.get_usuario_id(conn, session.get('user_id'))
            if not user or not user.get('ativo'):
                db.delete_sessions_by_user(conn, session.get('user_id'))
                session.clear()
                return False
            session['role']        = user.get('role', 'user')
            session['permissions'] = _permissions_from_user(user)
            session['grants'] = sorted(concessoes(user))
            session['funcionario_id'] = user.get('funcionario_id')
            session['nome'] = user.get('nome', '')
            # SEC-18: atualiza last_seen na atividade real de request — assim a
            # limpeza de sessões inativas (8h) não derruba quem está navegando
            # sem o heartbeat JS (/api/ping). Server-side vira a fonte de verdade.
            db.update_session_heartbeat(conn, token)
        finally:
            conn.close()
    session['last_activity'] = agora_br().isoformat()
    g._sessao_validada = (request._get_current_object(), session['user_id'], session['session_token'], session['last_activity'])
    return True

def _permissions_from_user(user):
    """Monta o dict de permissões a partir das colunas perm_* do usuário."""
    return {
        'ferramentas':   bool(user.get('perm_ferramentas')),
        'movimentacoes': bool(user.get('perm_movimentacoes')),
        'kits':          bool(user.get('perm_kits')),
        'estoque':       bool(user.get('perm_estoque')),
        'obras':         bool(user.get('perm_obras')),
        'funcionarios':  bool(user.get('perm_funcionarios')),
        'relatorios':    bool(user.get('perm_relatorios')),
        'configuracoes': bool(user.get('perm_configuracoes')),
        'cadastros':     bool(user.get('perm_cadastros')),
        'visualizacao':  bool(user.get('perm_visualizacao')),
        'diario':        bool(user.get('perm_diario')),
    }

def _has_perm(perm):
    if session.get('role') == 'admin':
        return True
    return bool(session.get('permissions', {}).get(perm, False))


def can(permission):
    """Usada tanto pelos endpoints quanto pelos controles renderizados."""
    if permission == 'cadastros.ver':
        return any(can(p) for p in TODAS if p.endswith('.gerenciar'))
    if permission not in TODAS or not session.get('user_id'):
        return False
    return session.get('role') == 'admin' or permission in session.get('grants', ())


def pode_operar(module, responsavel_id):
    if not can(module + '.operar'):
        return False
    if can(module + '.terceiros'):
        return True
    proprio = session.get('funcionario_id')
    return proprio is not None and responsavel_id is not None and str(proprio) == str(responsavel_id)


def pode_comprovante(module, responsavel_id):
    return can('relatorios.ver') or pode_operar(module, responsavel_id)


def can_route(endpoint):
    handler = current_app.view_functions.get(endpoint)
    if handler is None or not session.get('user_id'):
        return False
    if getattr(handler, 'administrator_only', False):
        return session.get('role') == 'admin'
    required = getattr(handler, 'required_permissions', ())
    return any(can(p) for p in required) if required else True


def acesso_negado(message='Seu perfil não autoriza esta ação.'):
    if request.path.startswith('/api/'):
        return jsonify(error=message), 403
    flash(message, 'error')
    return redirect(url_for('dashboard'))


def permission_required(*permissions):
    """OR explícito; escopo por responsável é conferido no fluxo do registro."""
    if not permissions or any(p not in TODAS and p != 'cadastros.ver' for p in permissions):
        raise ValueError('Permissão de rota desconhecida: ' + repr(permissions))
    def decorator(f):
        @functools.wraps(f)
        def decorated(*args, **kwargs):
            if not _check_session():
                if request.path.startswith('/api/'):
                    return jsonify(error='Sessão expirada. Entre novamente.'), 401
                flash('Faça login para continuar.', 'warning')
                return redirect(url_for('login', next=request.path))
            if not any(can(p) for p in permissions):
                return acesso_negado()
            return f(*args, **kwargs)
        decorated.required_permissions = permissions
        return decorated
    return decorator

# ── DECORADORES ───────────────────────────────────────────────────
def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not _check_session():
            if request.path.startswith('/api/'):
                return jsonify(error='Sessão expirada. Entre novamente.'), 401
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                abort(401)
            flash("Sessão expirada. Faça login novamente.", "warning")
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not _check_session():
            flash("Faça login para continuar.", "warning")
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            flash("Acesso exclusivo do administrador.", "error")
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    decorated.administrator_only = True
    return decorated

def perm_required(perm):
    """Decorator para rotas que exigem permissão específica."""
    def decorator(f):
        @functools.wraps(f)
        def decorated(*args, **kwargs):
            if not _check_session():
                flash("Faça login para continuar.", "warning")
                return redirect(url_for('login'))
            if not _has_perm(perm):
                flash("Você não tem permissão para acessar esta área.", "error")
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return decorated
    return decorator

def view_required(perm):
    """Decorator para rotas GET somente-leitura (estoque/ferramentas/kits/movimentações).
    Permite acesso se o usuário tem a permissão específica OU a permissão de
    visualização (read-only). Ações de mutação devem usar perm_required.
    """
    def decorator(f):
        @functools.wraps(f)
        def decorated(*args, **kwargs):
            if not _check_session():
                flash("Faça login para continuar.", "warning")
                return redirect(url_for('login'))
            if not (_has_perm(perm) or _has_perm('visualizacao')):
                flash("Você não tem permissão para acessar esta área.", "error")
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return decorated
    return decorator

# ── LOGIN / LOGOUT HELPERS ────────────────────────────────────────
def do_login(conn, username, password, ip):
    """Tenta login. Retorna (user_dict, erro_str)."""
    # Verifica bloqueio
    failures = db.count_failures(conn, username, ip, LOCKOUT_MINUTES)
    if failures >= MAX_FAILURES:
        remaining = LOCKOUT_MINUTES
        return None, f"Conta bloqueada por {remaining} min após {MAX_FAILURES} tentativas erradas."
    ip_failures = db.count_failures_by_ip(conn, ip, LOCKOUT_MINUTES)
    if ip_failures >= MAX_IP_FAILURES:
        return None, f"IP bloqueado por {LOCKOUT_MINUTES} min por tentativas excessivas."

    user = db.verify_usuario(conn, username, password)
    if not user:
        db.log_attempt(conn, username, ip, False)
        fails_now = db.count_failures(conn, username, ip, LOCKOUT_MINUTES)
        left = MAX_FAILURES - fails_now
        if left <= 0:
            return None, f"Conta bloqueada por {LOCKOUT_MINUTES} minutos."
        return None, f"Usuário ou senha incorretos. {left} tentativa(s) restante(s)."

    # Login OK
    db.log_attempt(conn, username, ip, True)
    db.update_last_login(conn, user['id'])
    db.log_access(conn, user['id'], user['username'], 'LOGIN', ip)

    # Cria registro de sessão persistente (presença online + force disconnect)
    ua = (request.headers.get('User-Agent') or '')[:200] if request else ''
    session_token = db.create_user_session(conn, user['id'], ip, ua)

    # Session rotation: zera qualquer estado anonimo previo (impede
    # session fixation, em que o atacante define o session_id antes do login).
    session.clear()
    session.permanent = True
    session['user_id']       = user['id']
    session['username']      = user['username']
    session['nome']          = user['nome']
    session['role']          = user['role']
    session['session_token'] = session_token
    session['funcionario_id'] = user.get('funcionario_id')
    session['last_activity'] = agora_br().isoformat()
    session['csrf_token']    = secrets.token_hex(32)
    session['permissions']   = _permissions_from_user(user)
    session['grants'] = sorted(concessoes(user))
    return user, None

def do_logout(conn):
    uid   = session.get('user_id')
    uname = session.get('username','?')
    token = session.get('session_token')
    if uid:
        db.log_access(conn, uid, uname, 'LOGOUT', request.remote_addr)
    if token:
        db.delete_session(conn, token)
    session.clear()
