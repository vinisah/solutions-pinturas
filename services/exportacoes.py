"""Linhas CSV sem inferir custos ausentes ou expor preços a operadores."""
from brasil import parse_numero
from services.custos import total_item_estoque


def _numero(valor):
    try:
        numero = parse_numero(valor)
        if not 0 <= numero <= 1e12:
            return None
        return numero
    except ValueError:
        return None


def linha_estoque(item, financeiro=False):
    quantidade = _numero(item.get('quantidade'))
    minimo = _numero(item.get('estoque_min'))
    linha = [item.get('id'), item.get('produto'), item.get('categoria'), item.get('unidade'),
             quantidade if quantidade is not None else 'A conferir',
             minimo if minimo is not None else 'A conferir']
    if financeiro:
        preco = _numero(item.get('preco_unit'))
        total = 'A conferir'
        if quantidade is not None and preco is not None:
            total = float(total_item_estoque(quantidade, preco))
        linha.extend([preco if preco is not None else 'A conferir', total])
    linha.append(item.get('fornecedor'))
    return linha
