"""Deploy completo para PythonAnywhere — Solutions Pinturas (pós Fase 5).

Versão atualizada que:
- Carrega .env automaticamente via python-dotenv
- Usa LOCAL dinâmico (parent dir deste script)
- Faz upload de todos os módulos novos (db/, routes/, helpers, constants, etc)
- Exclui lixo (tests/, htmlcov/, __pycache__, data.db, etc)
- Valida token via pre-deploy check
- Aguarda rate limit do PA com backoff exponencial

Uso:
    python scripts/deploy_pa.py

Variáveis necessárias em .env:
    PA_USERNAME=solutionspinturas
    PA_TOKEN=<seu_token_pythonanywhere>
"""
import os
import sys
import time
import fnmatch
import requests

# ─── 1. Carrega .env ─────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    HERE = os.path.dirname(os.path.abspath(__file__))
    ROOT = os.path.dirname(HERE)
    load_dotenv(os.path.join(ROOT, ".env"))
except ImportError:
    print("AVISO: python-dotenv não instalado. Variáveis devem estar no env.")
    HERE = os.path.dirname(os.path.abspath(__file__))
    ROOT = os.path.dirname(HERE)

USERNAME = os.environ.get("PA_USERNAME")
TOKEN    = os.environ.get("PA_TOKEN")

if not USERNAME or not TOKEN:
    print("ERRO: PA_USERNAME e PA_TOKEN são obrigatórios em .env ou env vars.")
    sys.exit(1)

BASE    = f"https://www.pythonanywhere.com/api/v0/user/{USERNAME}"
REMOTE  = f"/home/{USERNAME}/solutionspinturas"
HEADERS = {"Authorization": f"Token {TOKEN}"}

# ─── 2. Configuração de upload ────────────────────────────────────
UPLOAD_FILES = [
    "app.py", "database.py", "auth.py",
    "helpers.py", "constants.py", "rate_limiter.py", "exceptions.py",
    "pdf_nf.py",  # gerador de PDF nota fiscal — importado no topo de routes/kits,epi,centro_custo,movimentacoes
    "requirements.txt", "pytest.ini",
]

UPLOAD_DIRS = [
    "templates", "static", "db", "routes", "scripts",
]

EXCLUDE_DIRS = {
    "__pycache__", ".pytest_cache", "htmlcov", ".obsidian", ".claude",
    "graphify-out", "tests", "arquivados", "backups", "_pg_legado",
    "uploads",  # fotos do Diário: dados do usuário, não código — nunca sobrescrever as da produção
}

EXCLUDE_FILE_PATTERNS = [
    ".env", ".env*", ".secret_key", ".coverage", ".gitignore",
    "data.db", "*.db-journal", "*.db-wal", "*.db-shm", "*.log", "*.log.err",
    "iniciar.bat",  # script local Windows
    "2026-*.md", "Sem título.base", "Sem título.canvas",
    "get_estoque_movimentos_item().md",
    "*.pyc", "*.pyo",
]


# ─── 3. Helpers ──────────────────────────────────────────────────
def is_excluded_file(filename: str) -> bool:
    """True se o arquivo bate com algum padrão de exclusão."""
    for pattern in EXCLUDE_FILE_PATTERNS:
        if fnmatch.fnmatch(filename, pattern):
            return True
    return False


def _throttle_wait(resp, attempt: int) -> float:
    """Extrai segundos do corpo 429 da PA ('available in N second'); fallback backoff."""
    import re
    try:
        m = re.search(r"available in (\d+)", resp.text)
        if m:
            return int(m.group(1)) + 1.5  # margem
    except Exception:
        pass
    return 3 * (attempt + 1)


def upload_file(local_path: str, remote_path: str, retries: int = 6) -> bool:
    """Upload com backoff em 429 (respeita janela informada pela PA)."""
    url = f"{BASE}/files/path{remote_path}"
    for attempt in range(retries):
        with open(local_path, "rb") as f:
            r = requests.post(url, files={"content": f}, headers=HEADERS)
        if r.status_code in (200, 201):
            time.sleep(0.5)  # respeita rate limit PA
            return True
        if r.status_code == 429 and attempt < retries - 1:
            wait = _throttle_wait(r, attempt)
            print(f"  THROTTLE {remote_path}, esperando {wait:.0f}s...")
            time.sleep(wait)
            continue
        print(f"  ERR {remote_path} -> {r.status_code}: {r.text[:120]}")
        return False
    return False


# ─── 4. Pre-deploy check ─────────────────────────────────────────
def validate_token() -> bool:
    """Tenta GET em /cpu/ para validar token + permissões."""
    print("Validando token PA...")
    r = requests.get(f"{BASE}/cpu/", headers=HEADERS)
    if r.status_code == 200:
        print("  OK token válido")
        return True
    print(f"  ERRO token inválido ({r.status_code}): {r.text[:200]}")
    return False


# ─── 5. Coleta lista de uploads ──────────────────────────────────
def collect_uploads() -> list[tuple[str, str]]:
    """Retorna lista de (local_path, remote_path) para upload."""
    uploads = []

    # Arquivos raiz
    for fname in UPLOAD_FILES:
        local = os.path.join(ROOT, fname)
        if os.path.exists(local):
            uploads.append((local, f"{REMOTE}/{fname}"))
        else:
            print(f"  SKIP {fname} (arquivo não existe)")

    # Diretórios recursivos
    for dir_name in UPLOAD_DIRS:
        local_dir = os.path.join(ROOT, dir_name)
        if not os.path.isdir(local_dir):
            print(f"  SKIP {dir_name}/ (diretório não existe)")
            continue
        for root_dir, sub_dirs, files in os.walk(local_dir):
            # Filtra subdirs excluídos in-place
            sub_dirs[:] = [d for d in sub_dirs if d not in EXCLUDE_DIRS]
            for fname in files:
                if is_excluded_file(fname):
                    continue
                local_path = os.path.join(root_dir, fname)
                rel_path   = os.path.relpath(local_path, ROOT).replace("\\", "/")
                uploads.append((local_path, f"{REMOTE}/{rel_path}"))
    return uploads


# ─── 6. Reload webapp ────────────────────────────────────────────
def reload_webapp() -> bool:
    print("\nReloading web app...")
    r = requests.post(
        f"{BASE}/webapps/{USERNAME}.pythonanywhere.com/reload/",
        headers=HEADERS,
    )
    if r.status_code == 200:
        print("  OK web app recarregado")
        return True
    print(f"  ERRO reload {r.status_code}: {r.text[:200]}")
    return False


# ─── 7. Main ─────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print(f"  DEPLOY PA — Solutions Pinturas")
    print(f"  Local : {ROOT}")
    print(f"  Remoto: {REMOTE}")
    print(f"  User  : {USERNAME}")
    print("=" * 60)

    if not validate_token():
        sys.exit(2)

    uploads = collect_uploads()
    total   = len(uploads)
    print(f"\nTotal de arquivos para upload: {total}\n")

    errors = 0
    for idx, (local_path, remote_path) in enumerate(uploads, 1):
        rel = remote_path.replace(REMOTE + "/", "")
        ok  = upload_file(local_path, remote_path)
        status = "OK" if ok else "ERR"
        print(f"  [{idx}/{total}] {status:3} {rel}")
        if not ok:
            errors += 1

    if errors > 0:
        print(f"\n{errors} erro(s) no upload. NÃO recarregando webapp.")
        sys.exit(1)

    if not reload_webapp():
        sys.exit(3)

    print(f"\n{'=' * 60}")
    print(f"  Deploy concluído! {total} arquivos enviados.")
    print(f"  Acesse: https://{USERNAME}.pythonanywhere.com")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
