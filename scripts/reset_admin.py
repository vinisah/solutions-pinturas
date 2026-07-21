"""Reseta a senha do admin. SEC-08: gera senha ALEATÓRIA forte por execução
(nunca literal no código) e mostra uma única vez. Caminho do banco via env."""
import hashlib
import os
import secrets
import sqlite3

# Senha aleatória forte (CWE-798: sem credencial fixa no código).
password = secrets.token_urlsafe(16)
salt = secrets.token_hex(32)
h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()

# Caminho do banco: env var DB_PATH, ou data.db do projeto como padrão.
_default_db = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data.db")
db_path = os.environ.get("DB_PATH", _default_db)

conn = sqlite3.connect(db_path)
conn.execute("UPDATE usuarios SET senha_hash=?, salt=? WHERE username='admin'", (h, salt))
conn.commit()
rows = conn.total_changes
conn.close()

print("=" * 56)
print("  SENHA DO ADMIN REDEFINIDA — anote agora (não será mostrada de novo):")
print(f"  {password}")
print("=" * 56)
print(f"Banco: {db_path}")
print(f"Linhas atualizadas: {rows}")
if rows == 0:
    print("AVISO: nenhum usuário 'admin' encontrado nesse banco.")
