"""Rate limiter persistente em SQLite.

Substitui o dict em memória `_registro_attempts` que perdia estado em restart.
Tabela: rate_limit_attempts(scope TEXT, key TEXT, ts INTEGER).
"""
import time

# A tabela rate_limit_attempts (+ índice) é criada em database._ensure_columns,
# junto com as demais tabelas auxiliares. Não há criação separada aqui.


class RateLimiter:
    """Rate limiter por (scope, key). Persistente em SQLite.

    scope: namespace lógico (ex: 'registro', 'login_publico').
    key:   identificador da entidade limitada (ex: IP, username).

    Uso típico:
        rl = RateLimiter(conn, "registro", max_attempts=5, window_seconds=3600)
        if not rl.check(ip):
            return "bloqueado"
        rl.record(ip)
        ...
    """

    def __init__(self, conn, scope: str, max_attempts: int, window_seconds: int):
        if max_attempts < 1:
            raise ValueError(f"max_attempts deve ser >= 1, recebido {max_attempts}")
        if window_seconds < 1:
            raise ValueError(f"window_seconds deve ser >= 1, recebido {window_seconds}")
        self.conn            = conn
        self.scope           = scope
        self.max_attempts    = max_attempts
        self.window_seconds  = window_seconds

    def _count_recent(self, key: str) -> int:
        """Conta tentativas para (scope, key) dentro da janela atual."""
        cutoff = int(time.time()) - self.window_seconds
        row = self.conn.execute(
            "SELECT COUNT(*) FROM rate_limit_attempts "
            "WHERE scope=? AND key=? AND ts>=?",
            (self.scope, key, cutoff)
        ).fetchone()
        return int(row[0]) if row else 0

    def check(self, key: str) -> bool:
        """True se ainda permitido. False se já bateu max_attempts na janela."""
        return self._count_recent(key) < self.max_attempts

    def record(self, key: str) -> None:
        """Registra uma tentativa para (scope, key) com timestamp atual."""
        self.conn.execute(
            "INSERT INTO rate_limit_attempts (scope, key, ts) VALUES (?,?,?)",
            (self.scope, key, int(time.time()))
        )
        self.conn.commit()

    @staticmethod
    def cleanup(conn, max_age_seconds: int = 7 * 24 * 3600) -> int:
        """Remove tentativas antigas (default: > 7 dias). Retorna nº de linhas apagadas.
        Chamar periodicamente (ex.: 1× ao dia, ou a cada N requests) para limitar tabela.
        """
        cutoff = int(time.time()) - max_age_seconds
        cur = conn.execute("DELETE FROM rate_limit_attempts WHERE ts<?", (cutoff,))
        conn.commit()
        return cur.rowcount or 0
