"""Apresentação de entregas de EPI sem modificar o histórico armazenado."""
from brasil import data_br, data_hora_br, numero_br, parse_numero
from services.custos import data_movimento


def preparar_entrega(entrega):
    resultado = dict(entrega)
    dia = data_movimento(entrega.get('timestamp'))
    resultado['data_texto'] = data_br(dia) if dia else 'A conferir'
    resultado['data_hora_texto'] = data_hora_br(entrega.get('timestamp')) if dia else 'A conferir'
    resultado['quantidade_texto'] = 'A conferir'
    try:
        quantidade = parse_numero(entrega.get('quantidade'))
        if 0 < quantidade <= 1e12:
            resultado['quantidade_texto'] = numero_br(quantidade)
    except ValueError:
        pass
    unidade = entrega.get('unidade_snapshot')
    resultado['unidade'] = unidade.strip() if isinstance(unidade, str) and unidade.strip() else 'Não registrada'
    return resultado
