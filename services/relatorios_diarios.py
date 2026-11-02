"""Apresentação comum às saídas do diário, sem alterar os dados registrados."""
from brasil import numero_br, parse_numero


def percentual_texto(valor):
    if valor is None or valor == '':
        return ''
    try:
        numero = parse_numero(valor)
        if not 0 <= numero <= 100:
            raise ValueError()
        return f" ({numero_br(numero, 2).rstrip('0').rstrip(',')}%)"
    except (TypeError, ValueError):
        return ' (percentual inválido; conferir cadastro)'


def ausencia_pendencias_texto(diario):
    return ('Sem pendências no dia (confirmado).' if diario.get('sem_pendencias')
            else 'Pendências não informadas; ausência ainda não confirmada.')
