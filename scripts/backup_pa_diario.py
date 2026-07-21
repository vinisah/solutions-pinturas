# -*- coding: utf-8 -*-
"""Backup diário do banco — para agendar na aba *Tasks* da PythonAnywhere.

Copia data.db -> backups/data_AAAAMMDD_HHMMSS.db e mantém os N mais recentes.
Sem rede, sem dependências externas. Seguro de rodar a qualquer hora.

Agendar na PA (aba Tasks), diariamente:
    python3 /home/solutionspinturas/solutionspinturas/scripts/backup_pa_diario.py
"""
import os
import shutil
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "data.db")
DEST_DIR = os.path.join(ROOT, "backups")
RETENCAO = 14  # mantém os 14 backups mais recentes


def main():
    if not os.path.exists(SRC):
        print(f"[ERRO] banco nao encontrado: {SRC}")
        return 1
    os.makedirs(DEST_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(DEST_DIR, f"data_{stamp}.db")
    shutil.copy2(SRC, dest)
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
