"""Testes para _hash_pwd, verify_usuario, count_failures, log_attempt."""
import datetime
import pytest
import database as db


class TestHashPwd:
    def test_salt_gerado_quando_omitido(self):
        h1, s1 = db._hash_pwd("senha123")
        h2, s2 = db._hash_pwd("senha123")
        # Salts diferentes → hashes diferentes
        assert s1 != s2
        assert h1 != h2

    def test_mesmo_salt_mesma_senha_gera_mesmo_hash(self):
        h1, s = db._hash_pwd("MinhaSenh@", salt=None)
        h2, _ = db._hash_pwd("MinhaSenh@", salt=s)
        assert h1 == h2

    def test_senhas_diferentes_geram_hashes_diferentes(self):
        h1, s = db._hash_pwd("senha1")
        h2, _ = db._hash_pwd("senha2", salt=s)
        assert h1 != h2

    def test_hash_eh_hex(self):
        h, _ = db._hash_pwd("teste")
        # PBKDF2 sha256 → 64 chars hex
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)


class TestVerifyUsuario:
    def test_usuario_inexistente_retorna_none(self, conn):
        result = db.verify_usuario(conn, "nao_existe_xyz", "qualquer")
        assert result is None

    def test_senha_errada_retorna_none(self, conn):
        # admin existe (seed); senha errada → None
        result = db.verify_usuario(conn, "admin", "senha_errada_completamente")
        assert result is None

    def test_senha_correta_retorna_dict(self, conn):
        # Reset senha admin para valor conhecido
        h, s = db._hash_pwd("CorrectPwd@2026")
        conn.execute(
            "UPDATE usuarios SET senha_hash=?, salt=? WHERE username='admin'",
            (h, s)
        )
        conn.commit()
        result = db.verify_usuario(conn, "admin", "CorrectPwd@2026")
        assert result is not None
        assert result["username"] == "admin"


class TestLogAttempt:
    def test_log_attempt_falha_persiste(self, conn):
        before = conn.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
        db.log_attempt(conn, "teste_user", "127.0.0.1", False)
        after = conn.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
        assert after == before + 1

    def test_log_attempt_sucesso_persiste(self, conn):
        before = conn.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
        db.log_attempt(conn, "teste_user", "127.0.0.1", True)
        after = conn.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0]
        assert after == before + 1


class TestCountFailures:
    def test_zero_falhas_retorna_zero(self, conn):
        n = db.count_failures(conn, "fantasma_user_xyz", "1.2.3.4")
        assert n == 0

    def test_conta_falhas_dentro_da_janela(self, conn):
        # Insere 3 falhas recentes
        for _ in range(3):
            db.log_attempt(conn, "user_fail_test", "9.9.9.9", False)
        n = db.count_failures(conn, "user_fail_test", "9.9.9.9", minutes=30)
        assert n == 3

    def test_sucessos_nao_contam(self, conn):
        db.log_attempt(conn, "user_ok_test", "8.8.8.8", True)
        db.log_attempt(conn, "user_ok_test", "8.8.8.8", True)
        n = db.count_failures(conn, "user_ok_test", "8.8.8.8")
        assert n == 0

    def test_default_window_eh_30_minutos(self, conn):
        # Usa constante exportada
        assert db.LOGIN_FAILURE_WINDOW_MINUTES == 30


class TestConstantes:
    def test_hash_iterations_correto(self):
        assert db.HASH_ITERATIONS == 600_000

    def test_hash_algorithm(self):
        assert db.HASH_ALGORITHM == "sha256"

    def test_ferramenta_status_validos(self):
        assert db.FERRAMENTA_STATUS_VALIDOS == {"Disponível", "Em Uso", "Manutenção", "Para peças"}

    def test_score_penalty(self):
        assert db.SCORE_PENALTY_PER_ACTIVE_MOV == 5
