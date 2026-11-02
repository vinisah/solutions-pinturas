"""Validações compartilhadas do monólito, antes de qualquer escrita."""
from brasil import data_iso
from exceptions import ValidationError

DATAS = {
    "funcionarios": {"data_admissao": "Data de admissão"},
    "obras": {"data_inicio": "Data de início", "data_fim": "Previsão de término"},
    "movimentacoes": {"data": "Data de saída", "data_retorno": "Retorno previsto"},
    "diarios": {"data": "Data do diário"},
}


def normalizar_datas(area, dados):
    result = dict(dados)
    try:
        for key, label in DATAS.get(area, {}).items():
            if key in result:
                result[key] = data_iso(result[key], campo=label)
    except ValueError as error:
        raise ValidationError(str(error)) from None
    pair = {"obras": ("data_inicio", "data_fim"),
            "movimentacoes": ("data", "data_retorno")}.get(area)
    if pair and result.get(pair[0]) and result.get(pair[1]):
        if result[pair[1]] < result[pair[0]]:
            labels = DATAS[area]
            raise ValidationError(f"{labels[pair[1]]} não pode ser anterior à {labels[pair[0]].lower()}.")
    return result
