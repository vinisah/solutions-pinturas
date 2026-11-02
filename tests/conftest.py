"""Fixtures compartilhadas para suite pytest do Solutions Pinturas.

Cada fixture isola o teste do estado real:
- temp_db_path: cópia do data.db em arquivo temporário
- conn: conexão SQLite na cópia temp, com FK habilitado
- client: Flask test client apontando para temp DB, admin autenticado
- csrf_token: extrai CSRF da sessão do client
"""
import os
import secrets
import sys
import tempfile
import sqlite3
from pathlib import Path
import pytest

# Garante que o root do projeto esteja no sys.path antes de importar app/db.
HERE      = os.path.dirname(os.path.abspath(__file__))
ROOT      = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

ADMIN_PASSWORD = "TesteA1!" + secrets.token_urlsafe(24)
os.environ["ADMIN_PASSWORD"] = ADMIN_PASSWORD

# A configuração precisa existir ANTES da coleta: alguns testes importam app/db
# no nível de módulo. Nunca restaurar um snapshot sobre o banco operacional.
_SANDBOX = tempfile.TemporaryDirectory(prefix="autonomo_tests_")
_PRISTINE_DB = os.path.join(_SANDBOX.name, "pristine.db")
_DEFAULT_DB = os.path.join(_SANDBOX.name, "bootstrap.db")
os.environ["AUTONOMO_DATABASE"] = _DEFAULT_DB
os.environ["AUTONOMO_UPLOADS"] = os.path.join(_SANDBOX.name, "uploads")
os.environ["SECRET_KEY"] = secrets.token_hex(32)
os.environ.pop("BEHIND_PROXY", None)
os.environ.pop("FLASK_FORCE_HTTPS", None)
os.environ.pop("FLASK_ENV", None)


def _sqlite_snapshot(source, destination):
    """Inclui páginas do WAL e abre a origem exclusivamente para leitura."""
    origin = sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
    target = sqlite3.connect(destination)
    try:
        origin.backup(target)
    finally:
        target.close()
        origin.close()


_source = os.path.join(ROOT, "data.db")
if os.path.exists(_source):
    _sqlite_snapshot(_source, _PRISTINE_DB)
    _sqlite_snapshot(_PRISTINE_DB, _DEFAULT_DB)
else:
    import database as _db
    _db.init_db(seed=False)
    _sqlite_snapshot(_DEFAULT_DB, _PRISTINE_DB)


@pytest.fixture(scope="session", autouse=True)
def _pristine_data_db():
    yield
    # Esta pasta contém exclusivamente arquivos criados pelos testes.
    _SANDBOX.cleanup()


# ── Fixtures de DB ─────────────────────────────────────────────────
@pytest.fixture
def temp_db_path():
    """Banco exclusivo por teste, sem cópia de volta para a instalação."""
    with tempfile.TemporaryDirectory(prefix="case_", dir=_SANDBOX.name) as folder:
        path = os.path.join(folder, "data.db")
        _sqlite_snapshot(_PRISTINE_DB, path)
        yield path


@pytest.fixture(autouse=True)
def _isolate_default_database(monkeypatch, temp_db_path):
    """Protege inclusive testes que não solicitam conn/client explicitamente."""
    import database as db
    monkeypatch.setattr(db, "DB_PATH", temp_db_path)


@pytest.fixture
def conn(temp_db_path):
    """Conexão SQLite na DB temp. Aponta db.DB_PATH para temp durante o teste.
    Garante migrations idempotentes (user_sessions, rate_limit_attempts) via _ensure_columns.
    """
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path
    connection = db.get_conn()
    db._ensure_columns(connection)
    try:
        yield connection
    finally:
        connection.close()
        db.DB_PATH = original_path


@pytest.fixture
def conn_clean(temp_db_path):
    """Conexão DB temp com tabelas inicializadas mas SEM dados de seed.
    Útil para testes que precisam estado controlado.
    """
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path
    # Limpa tabelas mantendo schema
    connection = db.get_conn()
    db._ensure_columns(connection)
    tables = [
        "movimentacoes", "manutencoes", "componentes", "ferramentas",
        "estoque_movimentos", "estoque", "kit_itens", "kits",
        "obras", "funcionarios", "pedido_itens", "pedidos",
        "documentos_retirada", "kit_relatorios",
        "access_log", "login_attempts",
    ]
    for t in tables:
        try:
            connection.execute(f"DELETE FROM {t}")
        except Exception:
            pass
    connection.commit()
    try:
        yield connection
    finally:
        connection.close()
        db.DB_PATH = original_path


# ── Fixtures de Flask ──────────────────────────────────────────────
@pytest.fixture
def client(temp_db_path):
    """Flask test client com admin autenticado, apontando para DB temp."""
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path

    # Reset admin para senha conhecida + garantir schema novo (user_sessions)
    setup_conn = db.get_conn()
    db._ensure_columns(setup_conn)
    h, s = db._hash_pwd(ADMIN_PASSWORD)
    setup_conn.execute(
        "UPDATE usuarios SET senha_hash=?, salt=? WHERE username='admin'",
        (h, s)
    )
    setup_conn.commit()
    setup_conn.close()

    # Import tardio para usar DB_PATH já patchado
    import app
    test_client = app.app.test_client()

    # Login: pega CSRF token e autentica
    test_client.get("/login")
    with test_client.session_transaction() as sess:
        csrf = sess.get("csrf_token", "")
    test_client.post("/login", data={
        "username": "admin",
        "password": ADMIN_PASSWORD,
        "csrf_token": csrf,
    })

    yield test_client

    db.DB_PATH = original_path


@pytest.fixture
def client_anon(temp_db_path):
    """Flask test client SEM autenticação. Senha do admin reset para
    ADMIN_PASSWORD para que login POST tests consigam autenticar.
    """
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path

    # Reset senha admin + garante schema novo
    setup_conn = db.get_conn()
    db._ensure_columns(setup_conn)
    h, s = db._hash_pwd(ADMIN_PASSWORD)
    setup_conn.execute(
        "UPDATE usuarios SET senha_hash=?, salt=? WHERE username='admin'",
        (h, s)
    )
    setup_conn.commit()
    setup_conn.close()

    import app
    test_client = app.app.test_client()
    yield test_client
    db.DB_PATH = original_path


@pytest.fixture
def csrf_token(client):
    """Extrai CSRF token da sessão do client autenticado."""
    with client.session_transaction() as sess:
        return sess.get("csrf_token", "")


@pytest.fixture
def client_user(temp_db_path):
    """Test client logado como usuário COMUM (não-admin).
    perms: estoque + movimentacoes + visualizacao; vinculado a um funcionário.
    Retorna (client, csrf, funcionario_id).
    """
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path
    setup_conn = db.get_conn()
    db._ensure_columns(setup_conn)
    fid = setup_conn.execute(
        "INSERT INTO funcionarios (nome, funcao, status, data_admissao) VALUES (?,?,?,?)",
        ("Usuario Comum", "Pintor", "Ativo", "2024-01-01")
    ).lastrowid
    setup_conn.commit()
    db.insert_usuario(setup_conn, {
        "username": "comum", "nome": "Usuario Comum", "senha": "Comum@2026Forte",
        "role": "user", "ativo": 1, "funcionario_id": fid,
        "perm_estoque": "1", "perm_movimentacoes": "1", "perm_visualizacao": "1",
    })
    setup_conn.close()

    import app
    tc = app.app.test_client()
    tc.get("/login")
    with tc.session_transaction() as sess:
        csrf = sess.get("csrf_token", "")
    tc.post("/login", data={"username": "comum", "password": "Comum@2026Forte", "csrf_token": csrf})
    with tc.session_transaction() as sess:
        csrf = sess.get("csrf_token", "")
    yield tc, csrf, fid
    db.DB_PATH = original_path


@pytest.fixture
def client_viewer(temp_db_path):
    """Test client logado como usuário SOMENTE LEITURA (perm_visualizacao apenas).
    Deve poder ver (GET), mas ser bloqueado em qualquer POST de mutação.
    Retorna (client, csrf).
    """
    import database as db
    original_path = db.DB_PATH
    db.DB_PATH = temp_db_path
    setup_conn = db.get_conn()
    db._ensure_columns(setup_conn)
    db.insert_usuario(setup_conn, {
        "username": "leitor", "nome": "Somente Leitura", "senha": "Leitor@2026Forte",
        "role": "user", "ativo": 1,
        "perm_visualizacao": "1",  # só leitura — sem perm de mutação
    })
    setup_conn.close()

    import app
    tc = app.app.test_client()
    tc.get("/login")
    with tc.session_transaction() as sess:
        csrf = sess.get("csrf_token", "")
    tc.post("/login", data={"username": "leitor", "password": "Leitor@2026Forte", "csrf_token": csrf})
    with tc.session_transaction() as sess:
        csrf = sess.get("csrf_token", "")
    yield tc, csrf
    db.DB_PATH = original_path
