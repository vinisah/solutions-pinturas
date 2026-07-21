"""routes — módulos de rotas Flask agrupados por domínio.

Pattern: cada submódulo expõe `register(app)`. Não usa Flask Blueprints
para preservar nomes de endpoint flat (templates fazem `url_for('ferramentas')`).
"""
from . import core, auth as auth_routes, ferramentas, estoque, obras
from . import funcionarios, kits, movimentacoes, pedidos, api, admin
from . import centro_custo, epi, diario


def register_all(app):
    """Registra todas as rotas no Flask app."""
    for mod in (core, auth_routes, ferramentas, estoque, obras,
                funcionarios, kits, movimentacoes, pedidos, api, admin,
                centro_custo, epi, diario):
        mod.register(app)
