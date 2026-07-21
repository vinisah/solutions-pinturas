"""Cobertura completa de rate_limiter.py."""
import time
import pytest
from rate_limiter import RateLimiter


class TestRateLimiterValidacao:
    def test_max_attempts_zero_invalido(self, conn):
        with pytest.raises(ValueError):
            RateLimiter(conn, "x", max_attempts=0, window_seconds=60)

    def test_max_attempts_negativo_invalido(self, conn):
        with pytest.raises(ValueError):
            RateLimiter(conn, "x", max_attempts=-1, window_seconds=60)

    def test_window_zero_invalido(self, conn):
        with pytest.raises(ValueError):
            RateLimiter(conn, "x", max_attempts=5, window_seconds=0)


class TestRateLimiterFluxo:
    def test_check_permite_inicialmente(self, conn):
        rl = RateLimiter(conn, "fluxo1", max_attempts=3, window_seconds=60)
        assert rl.check("ip1") is True

    def test_permite_ate_o_limite_e_bloqueia_depois(self, conn):
        # Observa pelo check() (método usado em produção): tolera até max-1
        # registros e bloqueia ao atingir o limite.
        rl = RateLimiter(conn, "fluxo2", max_attempts=3, window_seconds=60)
        rl.record("ip2")
        assert rl.check("ip2") is True      # 1 < 3
        rl.record("ip2")
        assert rl.check("ip2") is True      # 2 < 3
        rl.record("ip2")
        assert rl.check("ip2") is False     # 3 >= 3 → bloqueado

    def test_bloqueia_apos_max(self, conn):
        rl = RateLimiter(conn, "fluxo3", max_attempts=2, window_seconds=60)
        rl.record("ip3")
        rl.record("ip3")
        assert rl.check("ip3") is False

    def test_isolamento_por_scope(self, conn):
        rl_a = RateLimiter(conn, "scopeA", max_attempts=2, window_seconds=60)
        rl_b = RateLimiter(conn, "scopeB", max_attempts=2, window_seconds=60)
        rl_a.record("ip_shared")
        rl_a.record("ip_shared")
        # Mesmo ip, scope diferente — ainda permitido
        assert rl_a.check("ip_shared") is False
        assert rl_b.check("ip_shared") is True

    def test_isolamento_por_key(self, conn):
        rl = RateLimiter(conn, "isoKey", max_attempts=1, window_seconds=60)
        rl.record("ipX")
        assert rl.check("ipX") is False
        assert rl.check("ipY") is True

    def test_continua_bloqueado_com_registros_extras(self, conn):
        rl = RateLimiter(conn, "rem", max_attempts=2, window_seconds=60)
        rl.record("ipR")
        rl.record("ipR")
        rl.record("ipR")  # extra (não deveria acontecer em uso normal)
        assert rl.check("ipR") is False


class TestCleanup:
    def test_cleanup_remove_antigos(self, conn):
        # Insere registros antigos diretamente
        old_ts = int(time.time()) - 10 * 24 * 3600  # 10 dias atrás
        conn.execute(
            "INSERT INTO rate_limit_attempts (scope, key, ts) VALUES (?,?,?)",
            ("cleanup_test", "ipold", old_ts)
        )
        new_ts = int(time.time())
        conn.execute(
            "INSERT INTO rate_limit_attempts (scope, key, ts) VALUES (?,?,?)",
            ("cleanup_test", "ipnew", new_ts)
        )
        conn.commit()
        removed = RateLimiter.cleanup(conn, max_age_seconds=7 * 24 * 3600)
        assert removed >= 1
        # Antigo sumiu, novo continua
        cnt_new = conn.execute(
            "SELECT COUNT(*) FROM rate_limit_attempts WHERE key='ipnew'"
        ).fetchone()[0]
        assert cnt_new == 1

    def test_cleanup_sem_antigos(self, conn):
        new_ts = int(time.time())
        conn.execute(
            "INSERT INTO rate_limit_attempts (scope, key, ts) VALUES (?,?,?)",
            ("cleanup2", "ipfresh", new_ts)
        )
        conn.commit()
        # Cleanup com janela enorme — nada remove
        removed = RateLimiter.cleanup(conn, max_age_seconds=365 * 24 * 3600)
        # Pode ter removido outros tests' data, mas o nosso continua
        cnt = conn.execute(
            "SELECT COUNT(*) FROM rate_limit_attempts WHERE key='ipfresh'"
        ).fetchone()[0]
        assert cnt == 1
