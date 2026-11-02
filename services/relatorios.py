"""Apresentação de registros históricos sem inferir movimentos de estoque."""
from brasil import parse_numero, numero_br, data_iso, data_br
import json


def preparar_movimento(movimento):
    m = dict(movimento)
    m['quantidade_texto'] = 'A conferir'
    m['quantidade_a_conferir'] = True
    m['mostrar_unidade'] = False
    try:
        quantidade = parse_numero(m.get('quantidade'))
        tipo = m.get('tipo')
        if tipo == 'Cadastro' and quantidade == 0:
            m['quantidade_texto'] = 'Sem alteração de saldo'
            m['quantidade_a_conferir'] = False
            return m
        if tipo in ('Entrada','Saída','Saldo inicial') and quantidade >= 0:
            sinal = '-' if tipo == 'Saída' else '+'
        elif tipo == 'Ajuste':
            sinal = '+' if quantidade > 0 else ('-' if quantidade < 0 else '')
        else:
            return m
        m['quantidade_texto'] = sinal + numero_br(abs(quantidade))
        m['mostrar_unidade'] = True
        m['quantidade_a_conferir'] = False
    except ValueError:
        pass
    return m


def preparar_kit(relatorio):
    r = dict(relatorio)
    try:
        itens = json.loads(r.get('itens_json'))
    except (ValueError,TypeError):
        itens = None
    r['itens_a_conferir'] = not isinstance(itens,list) or not itens or not all(isinstance(i,dict) for i in itens)
    r['itens'] = itens if not r['itens_a_conferir'] else []
    linhas = []
    for item in r['itens']:
        linha = dict(item)
        nome = next((item[k].strip() for k in ('item_nome', 'label', 'nome')
                     if isinstance(item.get(k), str) and item[k].strip()), '')
        linha['nome_texto'] = nome or 'Item a conferir'
        linha['quantidade_texto'] = 'A conferir'
        try:
            # Zero informado não deve ser substituído pelo campo alternativo.
            valor = item.get('quantidade') if 'quantidade' in item else item.get('qtd')
            quantidade = parse_numero(valor)
            if not 0 < quantidade <= 1e12:
                raise ValueError('Quantidade inválida')
            linha['quantidade_texto'] = numero_br(quantidade)
        except ValueError:
            r['itens_a_conferir'] = True
        if not nome:
            r['itens_a_conferir'] = True
        linhas.append(linha)
    r['itens'] = linhas
    try:
        r['data_saida_texto'] = data_br(data_iso(r.get('data_saida'), obrigatoria=True))
    except ValueError:
        r['data_saida_texto'] = 'A conferir'
    return r


def detalhar_kit(relatorio):
    r = preparar_kit(relatorio)
    r['nota'] = ('Registro histórico de saída de kit. Documento interno, sem valor fiscal. '
                 'Conferir os itens e a entrega antes de assinar.')
    if r['itens_a_conferir'] or r['data_saida_texto'] == 'A conferir':
        r['nota'] += ' Há dados incompletos ou inválidos a conferir neste registro.'
    return r
