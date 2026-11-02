"""Política única de autorização: ações explícitas e adaptação dos acessos antigos.

NULL em permissoes_json conserva o cadastro legado sem regravar usuários.
Após salvar na nova tela, somente as concessões explícitas são consideradas.
"""
import json

MODULOS = (
    ('ferramentas', 'Ferramentas', ('ver', 'gerenciar', 'excluir')),
    ('manutencoes', 'Manutenção e ferramentas para peças', ('ver', 'operar', 'reavaliar', 'financeiro')),
    ('movimentacoes', 'Movimentações de ferramentas', ('ver', 'operar', 'terceiros', 'corrigir')),
    ('kits', 'Kits', ('ver', 'operar', 'gerenciar', 'terceiros', 'aprovar', 'corrigir', 'excluir')),
    ('estoque', 'Estoque, EPI e uniformes', ('ver', 'operar', 'gerenciar', 'ajustar', 'excluir', 'financeiro')),
    ('pedidos', 'Pedidos', ('ver', 'operar', 'atender', 'excluir')),
    ('obras', 'Obras', ('ver', 'gerenciar', 'excluir', 'financeiro')),
    ('diario', 'Diário de Obras', ('ver', 'operar', 'aprovar', 'excluir')),
    ('apoio_obras', 'Clientes, equipes e setores', ('ver', 'gerenciar', 'excluir_setores', 'excluir')),
    ('funcionarios', 'Funcionários e análise por pessoa', ('ver', 'gerenciar', 'excluir')),
    ('relatorios', 'Relatórios gerais', ('ver',)),
)
ROTULOS = {
    'ver': 'Consultar', 'operar': 'Operar', 'gerenciar': 'Gerenciar cadastros',
    'terceiros': 'Operar por outros funcionários', 'aprovar': 'Aprovar',
    'corrigir': 'Corrigir registros', 'excluir': 'Excluir registros',
    'ajustar': 'Ajustar saldo com justificativa', 'atender': 'Atender e cancelar pedidos',
    'reavaliar': 'Reavaliar ferramentas para peças', 'financeiro': 'Consultar e informar valores',
    'excluir_setores': 'Excluir setores',
}
TODAS = frozenset(f'{modulo}.{acao}' for modulo, _, acoes in MODULOS for acao in acoes)
LEGADAS = ('ferramentas', 'movimentacoes', 'kits', 'estoque', 'obras', 'funcionarios',
           'relatorios', 'configuracoes', 'cadastros', 'visualizacao', 'diario')


def normalizar(concessoes):
    """Ações incluem consulta; poderes especiais não vêm de permissões de pessoas."""
    if not isinstance(concessoes, (list, tuple, set, frozenset)) or any(
            not isinstance(p, str) or p not in TODAS for p in concessoes):
        raise ValueError('Há uma permissão desconhecida. Reabra o formulário.')
    grants = set(concessoes)
    for permission in tuple(grants):
        module, action = permission.split('.')
        grants.add(module + '.ver')
        if action in ('terceiros', 'corrigir'):
            grants.add(module + '.operar')
        if action in ('excluir', 'excluir_setores') and module + '.gerenciar' in TODAS:
            grants.add(module + '.gerenciar')
        if action in ('ajustar', 'reavaliar'):
            grants.add(module + '.operar')
    # Operadores consultam o catálogo necessário, sem ganhar edição cadastral.
    if 'movimentacoes.operar' in grants or 'manutencoes.ver' in grants:
        grants.add('ferramentas.ver')
    return frozenset(grants)


def do_legado(user):
    grants = set()
    def add(module, *actions):
        grants.update(module + '.' + action for action in actions)
    if user.get('perm_ferramentas'):
        add('ferramentas', 'ver', 'gerenciar')
        add('manutencoes', 'ver', 'operar', 'financeiro')
    for module in ('movimentacoes', 'kits'):
        if user.get('perm_' + module):
            add(module, 'ver', 'operar')
            if user.get('perm_funcionarios'):
                add(module, 'terceiros')
    if user.get('perm_estoque'):
        add('estoque', 'ver', 'operar', 'gerenciar')
        add('pedidos', 'ver', 'operar', 'atender')
    if user.get('perm_obras'):
        add('obras', 'ver', 'gerenciar', 'financeiro')
    if user.get('perm_funcionarios'):
        add('funcionarios', 'ver', 'gerenciar')
    if user.get('perm_relatorios'):
        add('relatorios', 'ver')
    if user.get('perm_cadastros'):
        add('kits', 'gerenciar')
    if user.get('perm_diario'):
        add('diario', 'ver', 'operar')
        add('apoio_obras', 'ver', 'gerenciar', 'excluir_setores')
    if user.get('perm_visualizacao'):
        for module in ('ferramentas', 'movimentacoes', 'kits', 'estoque', 'pedidos', 'diario', 'apoio_obras'):
            add(module, 'ver')
    return normalizar(grants)


def concessoes(user):
    """Permissões atribuídas, sem transformar administrador em permissões salvas."""
    if user.get('permissoes_json') is None:
        return do_legado(user)
    try:
        value = json.loads(user['permissoes_json'])
        if not isinstance(value, dict) or value.get('versao') != 1:
            return frozenset()
        return normalizar(value['concessoes'])
    except (ValueError, TypeError, KeyError):
        return frozenset()  # dado inválido não ressuscita permissões antigas


def serializar(grants):
    return json.dumps({'versao': 1, 'concessoes': sorted(normalizar(grants))}, separators=(',', ':'))


def campos_formulario(dados):
    """Marcador obrigatório distingue formulário granular de chamadas legadas."""
    if dados.get('modelo_permissoes') != '1':
        raise ValueError('Reabra o cadastro para conferir as permissões atuais.')
    unknown = [k for k in dados if k.startswith('acesso_') and k[7:] not in TODAS]
    if unknown:
        raise ValueError('Há uma permissão desconhecida. Reabra o formulário.')
    grants = []
    for cap in TODAS:
        value = dados.get('acesso_' + cap)
        if value not in (None, '', '0', 0, False, '1', 1, True, 'on'):
            raise ValueError('Selecione permissões válidas.')
        if value in ('1', 1, True, 'on'):
            grants.append(cap)
    return normalizar(grants)


def resumo_formulario(user):
    if user and user.get('modelo_permissoes') == '1':
        try:
            return campos_formulario(user)
        except ValueError:
            return frozenset()
    return concessoes(user or {})


def legado_compativel(grants):
    """Projeção conservadora para eventual reversão de código; não amplia escopo."""
    g = normalizar(grants)
    checks = {
        'ferramentas': {'ferramentas.gerenciar', 'manutencoes.operar', 'manutencoes.financeiro'},
        'movimentacoes': {'movimentacoes.operar', 'movimentacoes.terceiros'},
        'kits': {'kits.operar'},
        'estoque': {'estoque.gerenciar', 'estoque.operar', 'pedidos.operar', 'pedidos.atender'},
        'obras': {'obras.gerenciar', 'obras.financeiro'},
        'funcionarios': {'funcionarios.gerenciar', 'movimentacoes.terceiros', 'kits.terceiros'},
        'relatorios': {'relatorios.ver'}, 'cadastros': {'kits.gerenciar'},
        'diario': {'diario.operar', 'apoio_obras.gerenciar', 'apoio_obras.excluir_setores'},
        'visualizacao': {m + '.ver' for m in ('ferramentas', 'movimentacoes', 'kits', 'estoque', 'pedidos', 'diario', 'apoio_obras')},
    }
    return {'perm_' + key: int(key in checks and checks[key] <= g) for key in LEGADAS}
