# Teste de carga (Locust)

Mede como o sistema se comporta com **vários usuários simultâneos** — para decidir
o teto de uso e se vale migrar de SQLite para Postgres no futuro.

> Não faz parte do `pytest`. É medição manual, rodada quando você quiser avaliar escala.

## Como rodar

1. Instale o Locust (uma vez):
   ```
   pip install locust
   ```
2. Suba o app localmente (ex.: `python app.py` → http://127.0.0.1:5000).
3. Rode o Locust apontando para o app:
   ```
   locust -f tests/load/locustfile.py --host http://127.0.0.1:5000
   ```
4. Abra **http://localhost:8089**, defina:
   - **Number of users** (ex.: 20, 50, 100) — usuários simultâneos
   - **Spawn rate** (ex.: 5/s) — velocidade de entrada
5. Observe **RPS** (requisições/seg), **tempo de resposta** (p95) e **falhas**.

## Credenciais
Use uma conta exclusiva do ambiente de teste. `LOAD_PASS` é obrigatória:
- Windows: `set LOAD_USER=admin & set LOAD_PASS=<senha-do-ambiente-de-teste>`
- Linux/Mac: `LOAD_USER=admin LOAD_PASS=<senha-do-ambiente-de-teste> locust ...`

## O que o teste simula
Cada usuário virtual faz login e navega: dashboard, ferramentas, estoque, movimentações,
busca e notificações — com pausas de 1–4s (comportamento realista).

## Como interpretar
- **p95 < 500ms e 0 falhas** com N usuários → aguenta bem esse N.
- **Falhas "database is locked" ou p95 disparando** → chegou ao teto do SQLite; considerar Postgres.

> Rode contra um banco de **teste/cópia**, nunca contra produção.
