# -*- coding: utf-8 -*-
"""Backup diário do banco — para agendar na aba *Tasks* da PythonAnywhere.

Copia data.db -> backups/data_AAAAMMDD_HHMMSS.db e mantém os N mais recentes.
Sem rede, sem dependências externas. Seguro de rodar a qualquer hora.

Agendar na PA (aba Tasks), diariamente:
    python3 /home/solutionspinturas/solutionspinturas/scripts/backup_pa_diario.py
"""
import os
import datetime
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "data.db")
DEST_DIR = os.path.join(ROOT, "backups")
RETENCAO = 14  # mantém os 14 backups mais recentes


def _criar_backup_sqlite(src, dest):
    """Cria um snapshot consistente, incluindo páginas ainda presentes no WAL."""
    origem = sqlite3.connect(src)
    destino = sqlite3.connect(dest)
    try:
        origem.backup(destino)
        check = destino.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise sqlite3.DatabaseError(f"integrity_check: {check}")
    except Exception:
        destino.close()
        origem.close()
        try:
            os.remove(dest)
        except OSError:
            pass
        raise
    destino.close()
    origem.close()


def main():
    if not os.path.exists(SRC):
        print(f"[ERRO] banco nao encontrado: {SRC}")
        return 1
    os.makedirs(DEST_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(DEST_DIR, f"data_{stamp}.db")
    try:
        _criar_backup_sqlite(SRC, dest)
    except (OSError, sqlite3.Error) as e:
        print(f"[ERRO] falha ao criar backup consistente: {e}")
        return 2
    print(f"[OK] backup criado: {dest} ({os.path.getsize(dest)} bytes)")

    # Retenção: remove os mais antigos além do limite
    backups = sorted(
        (f for f in os.listdir(DEST_DIR) if f.startswith("data_") and f.endswith(".db")),
        reverse=True,
    )
    for antigo in backups[RETENCAO:]:
        try:
            os.remove(os.path.join(DEST_DIR, antigo))
            print(f"[--] removido antigo: {antigo}")
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
