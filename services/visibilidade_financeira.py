"""Apresentação financeira por perfil, preservando registros originais."""
CAMPOS_FINANCEIROS = frozenset(('preco_unit', 'valor_unit', 'valor_total'))


def para_perfil(registro, financeiro=False):
    resultado = dict(registro)
    if not financeiro:
        for campo in CAMPOS_FINANCEIROS:
            resultado.pop(campo, None)
        # O formato legado é texto livre misturado a antes/depois de preços.
        # Não tentar separar por delimitadores que também podem vir dos dados.
        if resultado.get('tipo') == 'Cadastro':
            resultado['referencia'] = 'Cadastro atualizado. Detalhes disponíveis ao administrador.'
    return resultado


def dados_cadastro(dados, financeiro=False):
    resultado = dict(dados)
    if not financeiro:
        resultado.pop('preco_unit', None)
    return resultado
