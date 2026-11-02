"""Regressões da separação entre instalações e entre testes e operação."""
from pathlib import Path
import sqlite3

import database as db
import runtime_config
from tests.conftest import _sqlite_snapshot


def test_test_database_is_outside_installation(conn):
    operational = runtime_config.ROOT / "data.db"
    actual = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    assert actual.resolve() != operational.resolve()
    assert actual.resolve() == Path(db.DB_PATH).resolve()
    assert not actual.resolve().is_relative_to(runtime_config.ROOT)


def test_snapshot_preserves_committed_wal_without_changing_source(tmp_path):
    source = tmp_path / "source.db"
    target = tmp_path / "snapshot.db"
    connection = sqlite3.connect(source)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE items (name TEXT)")
        connection.execute("INSERT INTO items VALUES ('Registro recente')")
        connection.commit()
        _sqlite_snapshot(source, target)
        with sqlite3.connect(target) as snapshot:
            assert snapshot.execute("SELECT name FROM items").fetchone()[0] == "Registro recente"
            snapshot.execute("DELETE FROM items")
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    finally:
        connection.close()


def test_health_identifies_production_without_database_details(client_anon):
    response = client_anon.get('/_health')
    assert response.status_code == 200
    assert response.json == {'application': 'Solutions Pinturas', 'instance': runtime_config.INSTANCE_ID}
    assert str(runtime_config.ROOT) not in response.get_data(as_text=True)
    assert client_anon.application.config['SESSION_COOKIE_NAME'] == 'session'


def test_test_uploads_do_not_use_operational_folder():
    from routes.diario import _uploads_dir
    assert not Path(_uploads_dir()).resolve().is_relative_to(runtime_config.ROOT)
