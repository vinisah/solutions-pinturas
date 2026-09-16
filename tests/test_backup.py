"""Regressões do backup SQLite com WAL ativo."""
import sqlite3

from scripts import backup_pa_diario as backup


def test_backup_inclui_registro_ainda_no_wal(tmp_path):
    origem = tmp_path / "origem.db"
    destino = tmp_path / "backup.db"
    conn = sqlite3.connect(origem)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE registros (valor TEXT)")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("INSERT INTO registros VALUES ('registro-recente')")
    conn.commit()

    backup._criar_backup_sqlite(str(origem), str(destino))

    copia = sqlite3.connect(destino)
    assert copia.execute("SELECT valor FROM registros").fetchone()[0] == "registro-recente"
    assert copia.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    copia.close()
    conn.close()
