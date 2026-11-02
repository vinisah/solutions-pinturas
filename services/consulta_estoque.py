"""Busca e situação do estoque: somente leitura, dentro da seção solicitada."""
import re
import unicodedata
from functools import lru_cache

import database as db
from brasil import numero_seguro
from .custos import valor_legivel, total_item_estoque


SITUACOES = (('', 'Todos'), ('critico', 'Críticos'), ('adequado', 'Estoque adequado'))
CAMPOS = ('produto', 'categoria', 'tamanho', 'ca', 'fornecedor', 'observacoes', 'epi_grupo',
          'marca', 'modelo', 'codigo_interno', 'codigo_barras', 'localizacao', 'especificacoes')
# Equivalência apenas na busca aproximada; o nome cadastrado permanece intacto.
EQUIVALENTES = {'camiseta': 'camisa'}


def _normalizar(texto):
    return ''.join(c for c in unicodedata.normalize('NFD', str(texto or '').casefold())
                   if unicodedata.category(c) != 'Mn')


def _tokens(texto):
    return re.findall(r'[^\W_]+', _normalizar(texto))


def _distancia(a, b):
    """Distância de edição incluindo troca de duas letras vizinhas."""
    anterior = list(range(len(b) + 1))
    penultima = None
    for i, ca in enumerate(a, 1):
        atual = [i]
        for j, cb in enumerate(b, 1):
            valor = min(atual[-1] + 1, anterior[j] + 1, anterior[j - 1] + (ca != cb))
            if penultima is not None and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                valor = min(valor, penultima[j - 2] + 1)
            atual.append(valor)
        penultima, anterior = anterior, atual
    return anterior[-1]


def _aproximacao(termo, palavra):
    # Códigos, números e tamanhos curtos nunca são corrigidos por semelhança.
    if len(termo) < 4 or not termo.isalpha() or not palavra.isalpha():
        return None
    a = termo[:-1] if len(termo) >= 5 and termo.endswith('s') else termo
    b = palavra[:-1] if len(palavra) >= 5 and palavra.endswith('s') else palavra
    a, b = EQUIVALENTES.get(a, a), EQUIVALENTES.get(b, b)
    limite = 2 if min(len(a), len(b)) >= 7 else 1
    if abs(len(a) - len(b)) > limite:
        return None
    distancia = _distancia(a, b)
    return distancia if distancia <= limite else None


def _direto(termo, palavra):
    return termo == palavra if len(termo) <= 2 else termo in palavra


def _buscar(items, filtro):
    if not filtro:
        return items, False
    termos = tuple(dict.fromkeys(_tokens(filtro)))
    if not termos:
        return [], False
    registros = [(item, set(_tokens(' '.join(str(item.get(k) or '') for k in CAMPOS)))) for item in items]
    diretos = [item for item, palavras in registros if all(any(_direto(t, p) for p in palavras) for t in termos)]
    if diretos:
        return diretos, False

    @lru_cache(maxsize=8192)
    def custo(termo, palavra):
        return 0 if _direto(termo, palavra) else _aproximacao(termo, palavra)

    encontrados = []
    for item, palavras in registros:
        notas = [min((n for p in palavras if (n := custo(t, p)) is not None), default=None) for t in termos]
        if all(n is not None for n in notas):
            encontrados.append((sum(notas), item))
    encontrados.sort(key=lambda par: (par[0], _normalizar(par[1]['produto']), par[1]['id']))
    return [item for _, item in encontrados], bool(encontrados)


def listar(conn, tipo_item, filtro='', situacao=''):
    filtro = str(filtro or '').strip()[:120]
    situacao = situacao if situacao in dict(SITUACOES) else ''
    todos = db.get_estoque(conn, tipo_item=tipo_item)
    for item in todos:
        item['quantidade_exibida'] = numero_seguro(item.get('quantidade'), 0)
        item['minimo_exibido'] = numero_seguro(item.get('estoque_min'), 0)
        item['critico'] = item['quantidade_exibida'] <= item['minimo_exibido']
    encontrados, aproximada = _buscar(todos, filtro)
    contagens = {'': len(encontrados), 'critico': sum(i['critico'] for i in encontrados)}
    contagens['adequado'] = contagens[''] - contagens['critico']
    items = [i for i in encontrados if not situacao or i['critico'] == (situacao == 'critico')]
    valor_total, custos_pendentes = 0, 0
    for item in items:
        item['preco_conferido'] = valor_legivel(item.get('preco_unit'))
        item['total_conferido'] = total_item_estoque(item.get('quantidade'), item.get('preco_unit'))
        if item['total_conferido'] is None:
            custos_pendentes += 1
        else:
            valor_total += item['total_conferido']
    return {'items': items, 'filtro': filtro, 'situacao': situacao, 'situacoes': SITUACOES,
            'total': len(todos), 'contagens': contagens, 'aproximada': aproximada,
            'valor_total': valor_total, 'custos_pendentes': custos_pendentes}
