"""Testes para user_sessions: presença online + force disconnect."""
import time
import datetime
import pytest
import database as db


def _seed_user(conn, username="sess_user", role="user"):
    """Cria usuário e retorna id."""
    h, s = db._hash_pwd("DummyPwd@2026")
    cur = conn.execute(
        "INSERT INTO usuarios (username, nome, senha_hash, salt, role, ativo) "
        "VALUES (?,?,?,?,?,1)",
        (username, "Sess User", h, s, role)
    )
    conn.commit()
    return cur.lastrowid


# ── create / get / heartbeat / delete ─────────────────────────────
class TestSessionLifecycle:
    def test_create_session_returns_token(self, conn):
        uid = _seed_user(conn, "create_test")
        token = db.create_user_session(conn, uid, "1.2.3.4", "Mozilla/5.0")
        assert isinstance(token, str)
        assert len(token) == 40  # secrets.token_hex(20) → 40 hex chars

    def test_create_session_persists_row(self, conn):
        uid = _seed_user(conn, "persist_test")
        token = db.create_user_session(conn, uid, "5.6.7.8", "Chrome")
        row = db.get_session_by_token(conn, token)
        assert row is not None
        assert row["user_id"] == uid
        assert row["ip"]      == "5.6.7.8"
        assert row["user_agent"] == "Chrome"

    def test_create_session_truncates_long_ua(self, conn):
        uid = _seed_user(conn, "ua_trunc_test")
        long_ua = "x" * 500
        token = db.create_user_session(conn, uid, "1.1.1.1", long_ua)
        row = db.get_session_by_token(conn, token)
        assert len(row["user_agent"]) == 200

    def test_get_session_by_token_inexistente_retorna_none(self, conn):
        assert db.get_session_by_token(conn, "token_que_nao_existe") is None
        assert db.get_session_by_token(conn, "") is None

    def test_heartbeat_atualiza_last_seen(self, conn):
        uid = _seed_user(conn, "hb_test")
        token = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        # Força last_seen para 1 hora atrás
        old_ts = (datetime.datetime.now() - datetime.timedelta(hours=1)).isoformat(timespec='seconds')
        conn.execute("UPDATE user_sessions SET last_seen=? WHERE session_token=?", (old_ts, token))
        conn.commit()
        # Heartbeat
        db.update_session_heartbeat(conn, token)
        row = db.get_session_by_token(conn, token)
        # last_seen deve ser recente (< 10s)
        last_dt = datetime.datetime.fromisoformat(row["last_seen"])
        delta = (datetime.datetime.now() - last_dt).total_seconds()
        assert delta < 10

    def test_heartbeat_token_inexistente_noop(self, conn):
        # Não deve levantar exceção
        db.update_session_heartbeat(conn, "fantasma_token")
        db.update_session_heartbeat(conn, "")

    def test_delete_session_remove_row(self, conn):
        uid = _seed_user(conn, "del_test")
        token = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        db.delete_session(conn, token)
        assert db.get_session_by_token(conn, token) is None


# ── 2 logins simultâneos = 2 rows ─────────────────────────────────
class TestMultiSessions:
    def test_dois_logins_dois_browsers(self, conn):
        uid = _seed_user(conn, "multi_test")
        t1 = db.create_user_session(conn, uid, "10.0.0.1", "Firefox")
        t2 = db.create_user_session(conn, uid, "10.0.0.2", "Chrome")
        assert t1 != t2
        sessions = db.rows_to_dict(conn.execute(
            "SELECT * FROM user_sessions WHERE user_id=?", (uid,)).fetchall())
        assert len(sessions) == 2
        ips = {s["ip"] for s in sessions}
        assert ips == {"10.0.0.1", "10.0.0.2"}


# ── Online detection ──────────────────────────────────────────────
class TestOnlineDetection:
    def test_get_online_user_ids_inclui_users_ativos(self, conn):
        uid = _seed_user(conn, "online_test")
        db.create_user_session(conn, uid, "1.1.1.1", "UA")
        online = db.get_online_user_ids(conn, minutes=5)
        assert uid in online

    def test_get_online_user_ids_exclui_users_idle(self, conn):
        uid = _seed_user(conn, "idle_test")
        token = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        # Força last_seen 10min atrás
        old = (datetime.datetime.now() - datetime.timedelta(minutes=10)).isoformat(timespec='seconds')
        conn.execute("UPDATE user_sessions SET last_seen=? WHERE session_token=?", (old, token))
        conn.commit()
        online = db.get_online_user_ids(conn, minutes=5)
        assert uid not in online

    def test_get_online_user_ids_false_sem_sessoes(self, conn):
        uid = _seed_user(conn, "no_session_test")
        assert uid not in db.get_online_user_ids(conn, minutes=5)


# ── Cleanup ───────────────────────────────────────────────────────
class TestCleanup:
    def test_cleanup_remove_idle_acima_de_60min(self, conn):
        uid = _seed_user(conn, "cleanup_test")
        t1 = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        t2 = db.create_user_session(conn, uid, "2.2.2.2", "UA")
        # Força t1 para 70min atrás
        old = (datetime.datetime.now() - datetime.timedelta(minutes=70)).isoformat(timespec='seconds')
        conn.execute("UPDATE user_sessions SET last_seen=? WHERE session_token=?", (old, t1))
        conn.commit()
        removed = db.cleanup_stale_sessions(conn, minutes=60)
        assert removed >= 1
        # t2 continua
        assert db.get_session_by_token(conn, t2) is not None
        # t1 sumiu
        assert db.get_session_by_token(conn, t1) is None


# ── delete_session_by_id (owner check + admin) ────────────────────
class TestDeleteSessionById:
    def test_delete_by_id_admin_remove_qualquer(self, conn):
        uid = _seed_user(conn, "admin_del_test")
        token = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        sess = db.get_session_by_token(conn, token)
        ok = db.delete_session_by_id(conn, sess["id"], owner_user_id=None)
        assert ok is True
        assert db.get_session_by_token(conn, token) is None

    def test_delete_by_id_owner_match_remove(self, conn):
        uid = _seed_user(conn, "owner_match_test")
        token = db.create_user_session(conn, uid, "1.1.1.1", "UA")
        sess = db.get_session_by_token(conn, token)
        ok = db.delete_session_by_id(conn, sess["id"], owner_user_id=uid)
        assert ok is True

    def test_delete_by_id_owner_mismatch_nao_remove(self, conn):
        uid_a = _seed_user(conn, "owner_a")
        uid_b = _seed_user(conn, "owner_b")
        token = db.create_user_session(conn, uid_a, "1.1.1.1", "UA")
        sess = db.get_session_by_token(conn, token)
        # uid_b tenta deletar sessão de uid_a — não deve remover
        ok = db.delete_session_by_id(conn, sess["id"], owner_user_id=uid_b)
        assert ok is False
        assert db.get_session_by_token(conn, token) is not None


# ── Integração com auth.do_login / do_logout ──────────────────────
class TestAuthIntegration:
    def test_login_cria_user_session(self, client):
        """Após fixture client (que já logou admin), deve existir 1 row em user_sessions."""
        conn = db.get_conn()
        try:
            sessions = conn.execute(
                "SELECT * FROM user_sessions WHERE user_id="
                "(SELECT id FROM usuarios WHERE username='admin')"
            ).fetchall()
            assert len(sessions) >= 1
        finally:
            conn.close()

    def test_logout_remove_session(self, client, csrf_token):
        # Antes de logout: conta sessões do admin
        conn = db.get_conn()
        try:
            before = conn.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id="
                "(SELECT id FROM usuarios WHERE username='admin')"
            ).fetchone()[0]
        finally:
            conn.close()
        # Logout (POST + CSRF — rota mudou para POST-only)
        client.post("/logout", data={"csrf_token": csrf_token})
        # Depois: 1 a menos
        conn = db.get_conn()
        try:
            after = conn.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id="
                "(SELECT id FROM usuarios WHERE username='admin')"
            ).fetchone()[0]
        finally:
            conn.close()
        assert after == before - 1


# ── /api/ping endpoint ────────────────────────────────────────────
class TestApiPing:
    def test_ping_atualiza_heartbeat(self, client, csrf_token):
        # Pega token da sessão atual
        with client.session_transaction() as sess:
            token = sess.get('session_token')
        assert token, "client deveria ter session_token após login"

        # Captura last_seen ANTES do ping
        conn = db.get_conn()
        try:
            before = conn.execute(
                "SELECT last_seen FROM user_sessions WHERE session_token=?",
                (token,)
            ).fetchone()
        finally:
            conn.close()
        assert before is not None
        ls_before = before["last_seen"]

        # Força last_seen para 30min atrás
        old = (datetime.datetime.now() - datetime.timedelta(minutes=30)).isoformat(timespec='seconds')
        conn = db.get_conn()
        conn.execute("UPDATE user_sessions SET last_seen=? WHERE session_token=?", (old, token))
        conn.commit()
        conn.close()

        # POST /api/ping com CSRF via header
        response = client.post("/api/ping", headers={"X-CSRF-Token": csrf_token})
        assert response.status_code == 200
        assert response.get_json() == {"ok": True}

        # last_seen deve ter sido atualizado
        conn = db.get_conn()
        try:
            after = conn.execute(
                "SELECT last_seen FROM user_sessions WHERE session_token=?",
                (token,)
            ).fetchone()
        finally:
            conn.close()
        assert after["last_seen"] != old
        # Deve ser recente
        last_dt = datetime.datetime.fromisoformat(after["last_seen"])
        delta = (datetime.datetime.now() - last_dt).total_seconds()
        assert delta < 10


# ── Force disconnect via rota admin ───────────────────────────────
class TestForceDisconnect:
    def test_admin_encerra_sessao_de_outro_user(self, client, csrf_token):
        """Admin (client) cria sessão para outro user e encerra via rota."""
        conn = db.get_conn()
        try:
            uid = _seed_user(conn, "victim_user")
            token = db.create_user_session(conn, uid, "9.9.9.9", "UA-Victim")
            sess = db.get_session_by_token(conn, token)
            session_id = sess["id"]
        finally:
            conn.close()

        # Admin POST encerrar
        response = client.post(
            f"/admin/sessoes/encerrar/{session_id}",
            data={"csrf_token": csrf_token}
        )
        assert response.status_code == 302  # redirect setup

        # Sessão da victim deve ter sumido
        conn = db.get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM user_sessions WHERE id=?", (session_id,)
            ).fetchone()
        finally:
            conn.close()
        assert row is None

    def test_admin_encerra_sessao_inexistente_flash_warning(self, client, csrf_token):
        response = client.post(
            "/admin/sessoes/encerrar/99999999",
            data={"csrf_token": csrf_token},
            follow_redirects=True
        )
        assert response.status_code == 200  # follow_redirects → /setup retorna 200
        # mensagem warning aparece no flash
        assert "não encontrada".encode("utf-8") in response.data


# ── Revogação remota expira sessão ────────────────────────────────
class TestSessionRevocation:
    def test_check_session_falha_se_token_revogado(self, client, csrf_token):
        """Se admin remove a row de user_sessions, próximo request da sessão
        é redirecionado para login."""
        # Pega token da sessão atual do client
        with client.session_transaction() as sess:
            token = sess.get('session_token')

        # Remove a row diretamente do DB (simula admin desconectando)
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM user_sessions WHERE session_token=?", (token,))
            conn.commit()
        finally:
            conn.close()

        # Próxima requisição em rota protegida deve redirecionar para login
        response = client.get("/ferramentas")
        assert response.status_code == 302
        # Verifica que o redirect aponta para /login
        location = response.headers.get("Location", "")
        assert "/login" in location
