# -*- coding: utf-8 -*-
"""Teste de carga (Locust) — simula usuários navegando no sistema.

NÃO roda no pytest/CI. Ferramenta de medição manual.

Uso:
    pip install locust
    # com o app rodando local (ex.: http://127.0.0.1:5000):
    locust -f tests/load/locustfile.py --host http://127.0.0.1:5000
    # abra http://localhost:8089 e defina nº de usuários

Credenciais de teste via ambiente:
    set LOAD_USER=admin & set LOAD_PASS=...   (Windows)
    LOAD_USER=admin LOAD_PASS=... locust ...  (Linux)
"""
import os
import re
from locust import HttpUser, task, between

USER = os.environ.get("LOAD_USER", "admin")
PASS = os.environ["LOAD_PASS"]  # Obrigatória; nunca usar a senha de produção.

_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


class UsuarioSistema(HttpUser):
    wait_time = between(1, 4)  # pausa entre ações, como um humano

    def on_start(self):
        """Login no início de cada usuário virtual."""
        r = self.client.get("/login")
        m = _CSRF.search(r.text)
        token = m.group(1) if m else ""
        self.client.post("/login", data={
            "username": USER, "password": PASS, "csrf_token": token,
        }, name="POST /login")

    @task(5)
    def dashboard(self):
        self.client.get("/", name="GET / (dashboard)")

    @task(4)
    def ferramentas(self):
        self.client.get("/ferramentas", name="GET /ferramentas")

    @task(3)
    def estoque(self):
        self.client.get("/estoque", name="GET /estoque")

    @task(3)
    def movimentacoes(self):
        self.client.get("/movimentacoes", name="GET /movimentacoes")

    @task(2)
    def busca(self):
        self.client.get("/api/search?q=ma", name="GET /api/search")

    @task(2)
    def notificacoes(self):
        self.client.get("/api/notificacoes", name="GET /api/notificacoes")

    @task(1)
    def pedidos(self):
        self.client.get("/pedidos", name="GET /pedidos")
