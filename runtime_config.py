"""Configuração da instalação única; não depende do diretório do terminal."""
import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "Solutions Pinturas"
HOST = "127.0.0.1"
LISTEN_HOST = HOST
PORT = int(os.environ.get("AUTONOMO_PORT", "5001"))
DATABASE_PATH = Path(os.environ.get("AUTONOMO_DATABASE", ROOT / "data.db")).resolve()
UPLOADS_PATH = Path(os.environ.get("AUTONOMO_UPLOADS", ROOT / "uploads")).resolve()
INSTANCE_ID = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:24]
SESSION_COOKIE_NAME = "session"
