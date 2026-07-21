"""Smoke test bateria — usa DB temp, restaura cleanup ao final."""
import os, sys, shutil, tempfile

os.environ['ADMIN_PASSWORD'] = 'TestAdmin@2026!'
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

src = os.path.join(HERE, 'data.db')
tmpdb = tempfile.NamedTemporaryFile(suffix='.db', delete=False).name
shutil.copy(src, tmpdb)

import database as db
db.DB_PATH = tmpdb
conn = db.get_conn()
h, s = db._hash_pwd('TestAdmin@2026!')
conn.execute("UPDATE usuarios SET senha_hash=?, salt=? WHERE username='admin'", (h, s))
conn.commit()
conn.close()

import app
client = app.app.test_client()
fails = []

def check(name, cond):
    mark = 'OK' if cond else 'FAIL'
    print(f'[{mark}] {name}')
    if not cond:
        fails.append(name)

# === LOGIN ===
client.get('/login')
with client.session_transaction() as sess:
    csrf = sess.get('csrf_token', '')
r = client.post('/login', data={'username': 'admin', 'password': 'TestAdmin@2026!', 'csrf_token': csrf})
with client.session_transaction() as sess:
    csrf = sess.get('csrf_token', '')

# === 1. GET ROUTES ===
print('\n--- GET ROTAS (32) ---')
rotas = [
    '/', '/ferramentas', '/ferramentas/categorias', '/ferramentas/marcas',
    '/ferramentas/nova', '/estoque', '/estoque/novo', '/obras', '/obras/nova',
    '/funcionarios', '/funcionarios/novo', '/movimentacoes', '/movimentacoes/nova',
    '/kits', '/kits/retirar', '/kits/movimentacoes', '/cadastros/kits', '/cadastros/kits/novo', '/documentos', '/manutencoes', '/relatorios',
    '/cadastros', '/admin/lixeira', '/setup', '/pedidos', '/pedidos/novo', '/analise-funcionarios',
    '/api/ferramentas', '/api/estoque', '/api/notificacoes',
    '/api/dashboard/movs-por-mes', '/api/search?q=lixadeira',
    '/exportar/ferramentas', '/exportar/estoque', '/exportar/obras', '/exportar/funcionarios',
    '/exportar/movimentacoes', '/exportar/pedidos',
]
for u in rotas:
    r = client.get(u)
    check(f'GET {u}', r.status_code in (200, 302))

# === 2. CRUD marca ===
print('\n--- CRUD MARCA ---')
client.post('/ferramentas/marcas', data={'csrf_token': csrf, 'acao': 'add', 'nome': 'Bosch_TEST'})
# Verifica via DB (HTML contem flash msg que ecoa o nome no redirect)
conn = db.get_conn()
marcas_add = db.get_marcas_ferramenta(conn)
conn.close()
check('Marca persistida', 'Bosch_TEST' in marcas_add)
client.post('/ferramentas/marcas', data={'csrf_token': csrf, 'acao': 'del', 'nome': 'Bosch_TEST'})
conn = db.get_conn()
marcas_del = db.get_marcas_ferramenta(conn)
conn.close()
check('Marca removida', 'Bosch_TEST' not in marcas_del)

# === 3. CRUD categoria regressao ===
print('\n--- CRUD CATEGORIA (regressao) ---')
client.post('/ferramentas/categorias', data={'csrf_token': csrf, 'acao': 'add', 'nome': 'CatTeste'})
conn = db.get_conn()
cats_add = db.get_categorias_ferramenta(conn)
conn.close()
check('Categoria persistida', 'CatTeste' in cats_add)
client.post('/ferramentas/categorias', data={'csrf_token': csrf, 'acao': 'del', 'nome': 'CatTeste'})
conn = db.get_conn()
cats_del = db.get_categorias_ferramenta(conn)
conn.close()
check('Categoria removida', 'CatTeste' not in cats_del)

# === 4. CRUD ferramenta com marca ===
print('\n--- CRUD FERRAMENTA + MARCA ---')
client.post('/ferramentas/marcas', data={'csrf_token': csrf, 'acao': 'add', 'nome': 'TestBrand'})
client.post('/ferramentas/categorias', data={'csrf_token': csrf, 'acao': 'add', 'nome': 'TestCat'})
r = client.post('/ferramentas/nova', data={
    'csrf_token': csrf, 'tipo': 'TestCat', 'marca': 'TestBrand',
    'status': 'Disponivel', 'local': 'Deposito', 'responsavel_id': ''
})
check('Insert ferramenta redirect', r.status_code == 302)
r = client.get('/ferramentas')
check('Marca aparece na listagem', b'TestBrand' in r.data)

r = client.get('/exportar/ferramentas')
check('CSV inclui coluna Marca', b'Marca' in r.data)

# === 5. CRUD funcionario ===
print('\n--- CRUD FUNCIONARIO ---')
client.post('/funcionarios/novo', data={
    'csrf_token': csrf, 'nome': 'Joao Teste', 'funcao': 'Pintor',
    'telefone': '1234', 'email': '', 'status': 'Ativo',
    'data_admissao': '', 'observacoes': ''
})
r = client.get('/funcionarios')
check('Funcionario listado', b'Joao Teste' in r.data)

# === 6. CRUD obra ===
print('\n--- CRUD OBRA ---')
client.post('/obras/nova', data={
    'csrf_token': csrf, 'nome': 'Obra Teste', 'cliente': 'X', 'endereco': 'Y',
    'status': 'Em Andamento', 'data_inicio': '2026-01-01', 'data_fim': '',
    'valor': '1000', 'equipe': '', 'observacoes': ''
})
r = client.get('/obras')
check('Obra listada', b'Obra Teste' in r.data)

# === 7. CRUD estoque ===
print('\n--- CRUD ESTOQUE ---')
client.post('/estoque/novo', data={
    'csrf_token': csrf, 'produto': 'TintaTeste', 'categoria': 'Tinta',
    'unidade': 'L', 'quantidade': '10', 'estoque_min': '5', 'preco_unit': '30',
    'fornecedor': 'X', 'observacoes': ''
})
r = client.get('/estoque')
check('Estoque listado', b'TintaTeste' in r.data)

# === 8. SECURITY ===
print('\n--- SECURITY ---')
r = client.get('/login')
csp = r.headers.get('Content-Security-Policy', '')
check('CSP tem script-src-attr (fix theme toggle/sidebar)', 'script-src-attr' in csp)
check('CSP tem nonce-', 'nonce-' in csp)
check('X-Frame-Options SAMEORIGIN', r.headers.get('X-Frame-Options') == 'SAMEORIGIN')
check('X-Content-Type-Options nosniff', r.headers.get('X-Content-Type-Options') == 'nosniff')
check('Referrer-Policy presente', bool(r.headers.get('Referrer-Policy')))

big = b'a=' + b'X' * (3 * 1024 * 1024)
r = client.post('/login', data=big, content_type='application/x-www-form-urlencoded')
# O limite (MAX_CONTENT_LENGTH=2MiB) dispara RequestEntityTooLarge e o form NÃO é
# processado; o errorhandler 413 do app converte num redirect amigável (302). Ou
# seja: bloqueado com 413 cru OU com o 302 amigável — ambos significam rejeitado.
check('DoS 3MiB bloqueado (413/302)', r.status_code in (413, 302))

# === 9. LOGOUT + AUDIT ===
print('\n--- LOGOUT + AUDIT LOG ---')
conn = db.get_conn()
logs_before = conn.execute("SELECT COUNT(*) FROM access_log").fetchone()[0]
fid_row = conn.execute("SELECT id FROM funcionarios WHERE nome='Joao Teste'").fetchone()
fid = fid_row[0] if fid_row else None
conn.close()

if fid:
    client.post('/funcionarios/excluir/' + str(fid), data={'csrf_token': csrf})

conn = db.get_conn()
logs_after = conn.execute("SELECT COUNT(*) FROM access_log").fetchone()[0]
last = conn.execute("SELECT acao FROM access_log ORDER BY id DESC LIMIT 1").fetchone()
conn.close()
check('Audit log incremento apos delete', logs_after > logs_before)
check('Log contem DELETE', last and 'DELETE' in (last[0] or ''))

r = client.post('/logout', data={'csrf_token': csrf})
check('Logout 302', r.status_code == 302)
r = client.get('/ferramentas')
check('Rota protegida apos logout -> 302', r.status_code == 302)

# === FINAL ===
print()
print('=' * 50)
print(f'TOTAL FALHAS: {len(fails)}')
if fails:
    for f in fails:
        print('  FAIL:', f)
    sys.exit(1)

print('TUDO PASSOU')
os.unlink(tmpdb)
