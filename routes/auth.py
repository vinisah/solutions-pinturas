"""routes.auth — login, logout, registro público, gerenciamento de usuários."""
import re
import sqlite3
from urllib.parse import urlparse

# SEC-21: username permitido — 3 a 32 chars, letras/números/. _ -
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
from flask import render_template, request, redirect, url_for, flash, session

import database as db
import auth as auth_module
from helpers import _conn, _ip, _audit
from rate_limiter import RateLimiter
from constants import REGISTRO_MAX_TENTATIVAS, RATE_LIMIT_WINDOW_SECONDS


def _safe_next(url):
    """SEC-17: só aceita caminho relativo INTERNO ('/...'); senão string vazia.
    Evita open-redirect (POST) e reflexão de valor não-confiável no template (GET)."""
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return ""
    p = urlparse(url)
    if p.netloc or p.scheme:
        return ""
    return url


def register(app):

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if session.get('user_id'):
            return redirect(url_for('dashboard'))
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            conn = _conn()
            user, erro = auth_module.do_login(conn, username, password, _ip())
            conn.close()
            if user:
                next_url = _safe_next(request.form.get("next") or "")
                return redirect(next_url or url_for('dashboard'))
            flash(erro, "error")
        return render_template("login.html", next=_safe_next(request.args.get('next', '')))

    @app.route("/logout", methods=["POST"])
    def logout():
        conn = _conn()
        auth_module.do_logout(conn)
        conn.close()
        flash("Você saiu do sistema.", "info")
        return redirect(url_for('login'))

    @app.route("/registro", methods=["GET", "POST"])
    def registro():
        """Auto-cadastro público. Rate limited via tabela rate_limit_attempts."""
        if session.get('user_id'):
            return redirect(url_for('dashboard'))
        if request.method == "POST":
            ip = _ip()
            conn = _conn()
            try:
                rl = RateLimiter(conn, scope="registro",
                                 max_attempts=REGISTRO_MAX_TENTATIVAS,
                                 window_seconds=RATE_LIMIT_WINDOW_SECONDS)
                if not rl.check(ip):
                    flash("Muitas tentativas. Aguarde 1 hora antes de tentar novamente.", "error")
                    return render_template("form_registro.html")

                nome     = request.form.get("nome", "").strip()
                username = request.form.get("username", "").strip()
                senha    = request.form.get("senha", "")
                senha2   = request.form.get("senha2", "")
                if not nome or not username or not senha:
                    flash("Preencha todos os campos.", "error")
                    return render_template("form_registro.html")
                if not _USERNAME_RE.match(username):  # SEC-21
                    flash("Username inválido: use 3 a 32 caracteres (letras, números, . _ -).", "error")
                    return render_template("form_registro.html")
                ok, msg = auth_module.check_strong_password(senha)
                if not ok:
                    flash(f"Senha inválida: {msg}", "error")
                    return render_template("form_registro.html")
                if senha != senha2:
                    flash("As senhas não coincidem.", "error")
                    return render_template("form_registro.html")
                rl.record(ip)  # conta a tentativa SÓ após passar as validações (não queima erro de form)
                ok, msg = db.insert_usuario_pendente(conn, nome, username, senha)
                if ok:
                    flash("Solicitação enviada! Aguarde a aprovação de um administrador.", "success")
                    return redirect(url_for("login"))
                flash(msg, "error")
                return render_template("form_registro.html")
            finally:
                conn.close()
        return render_template("form_registro.html")

    @app.route("/setup/usuarios/novo", methods=["GET", "POST"])
    @auth_module.admin_required
    def novo_usuario():
        conn = _conn()
        try:
            funcs = db.get_funcionarios(conn)
            if request.method == "POST":
                form_data = request.form.to_dict()
                ok, msg = auth_module.check_strong_password(form_data.get("senha", ""))
                if not ok:
                    flash(f"Senha fraca: {msg}", "error")
                    return render_template("form_usuario.html", item=None, acao="Novo", funcionarios=funcs)
                try:
                    db.insert_usuario(conn, form_data)
                    flash(f"Usuário '{form_data['username']}' criado com sucesso!", "success")
                    return redirect(url_for("setup"))
                except sqlite3.IntegrityError:
                    flash("Erro: username já existe.", "error")
                except db.ValidationError as e:
                    flash(f"Erro: {e}", "error")
                return render_template("form_usuario.html", item=None, acao="Novo", funcionarios=funcs)
            return render_template("form_usuario.html", item=None, acao="Novo", funcionarios=funcs)
        finally:
            conn.close()

    @app.route("/setup/usuarios/editar/<int:id_>", methods=["GET", "POST"])
    @auth_module.admin_required
    def editar_usuario(id_):
        conn = _conn()
        try:
            item = db.get_usuario_id(conn, id_)
            if not item:
                flash("Usuário não encontrado.", "warning")
                return redirect(url_for("setup"))
            funcs = db.get_funcionarios(conn)
            if request.method == "POST":
                form_data = request.form.to_dict()
                if form_data.get("senha", "").strip():
                    ok, msg = auth_module.check_strong_password(form_data["senha"])
                    if not ok:
                        flash(f"Senha fraca: {msg}", "error")
                        return render_template("form_usuario.html", item=item, acao="Editar", funcionarios=funcs)
                try:
                    db.update_usuario(conn, id_, form_data)
                except db.ValidationError as e:
                    flash(str(e), "error")
                    return render_template("form_usuario.html", item=item,
                                           acao="Editar", funcionarios=funcs)
                # SEC-06: força re-login com permissões/estado novos — MAS não derruba
                # a própria sessão do admin que está editando a si mesmo (a re-checagem
                # de _check_session já re-hidrata role/perms a cada request).
                if id_ != session.get("user_id"):
                    db.delete_sessions_by_user(conn, id_)
                flash("Usuário atualizado!", "success")
                return redirect(url_for("setup"))
            return render_template("form_usuario.html", item=item, acao="Editar", funcionarios=funcs)
        finally:
            conn.close()

    @app.route("/setup/usuarios/excluir/<int:id_>", methods=["POST"])
    @auth_module.admin_required
    def excluir_usuario(id_):
        conn = _conn()
        try:
            item = db.get_usuario_id(conn, id_)
            if item and item.get('role') != 'admin':
                db.delete_usuario(conn, id_)
                db.delete_sessions_by_user(conn, id_)  # SEC-06: encerra sessões do excluído
                _audit(conn, f"DELETE usuario id={id_} username={item.get('username','?')}")
                flash(f"Usuário '{item['username']}' excluído.", "success")
            else:
                flash("Não é possível excluir o administrador.", "error")
        finally:
            conn.close()
        return redirect(url_for("setup"))

    @app.route("/setup/pendentes/aprovar/<int:id_>", methods=["POST"])
    @auth_module.admin_required
    def aprovar_pendente(id_):
        conn = _conn()
        ok = db.aprovar_usuario_pendente(conn, id_)
        conn.close()
        if ok:
            flash("Usuário aprovado e criado com sucesso!", "success")
        else:
            flash("Erro ao aprovar — usuário pode já existir.", "error")
        return redirect(url_for("setup"))

    @app.route("/setup/pendentes/rejeitar/<int:id_>", methods=["POST"])
    @auth_module.admin_required
    def rejeitar_pendente(id_):
        conn = _conn()
        db.rejeitar_usuario_pendente(conn, id_)
        conn.close()
        flash("Solicitação rejeitada.", "success")
        return redirect(url_for("setup"))
