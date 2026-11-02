"""Famílias de apresentação configuradas por categoria, sem mudar equipamentos."""
import re

from exceptions import ValidationError
from services.consulta_movimentacoes import normalizar
from services.transacoes import transacao


# Correspondências explícitas de tipos conhecidos. Tipos novos ficam separados
# até que o operador escolha uma família no cadastro de categorias.
PADROES = {
    'Lixadeira Elétrica': 'Lixadeiras',
    'Lixadeira de Teto': 'Lixadeiras',
    'Lixadeira de Parede': 'Lixadeiras',
    'Lixadeira de Piso': 'Lixadeiras',
    'Esmerilhadeira': 'Esmerilhadeiras',
    'Furadeira': 'Furadeiras',
    'Extensão 30m': 'Extensões',
    'Escada Alumínio 6m': 'Escadas',
    'Escada Fibra 3m': 'Escadas',
}
_PADROES_NORMALIZADOS = {normalizar(k): v for k, v in PADROES.items()}


def ensure_schema(conn, add_column):
    # NULL usa o padrão explícito. Vazio, salvo pelo operador, separa o tipo.
    add_column(conn, 'categorias_ferramenta', 'familia', 'TEXT')


def familia_exibida(tipo, configurada=None):
    if configurada is not None:
        return configurada.strip() or tipo
    return _PADROES_NORMALIZADOS.get(normalizar(tipo), tipo)


def catalogo(conn):
    return [dict(r) for r in conn.execute(
        'SELECT id, nome, familia FROM categorias_ferramenta ORDER BY nome')]


def salvar(conn, tipo, familia, esperada, *, commit=True):
    tipo = (tipo or '').strip()
    familia = ' '.join((familia or '').split())
    if not tipo or len(tipo) > 200 or len(familia) > 100:
        raise ValidationError('Informe uma família com até 100 caracteres.')
    with transacao(conn, commit=commit):
        row = conn.execute('SELECT familia FROM categorias_ferramenta WHERE nome=?', (tipo,)).fetchone()
        if row is None:
            raise ValidationError('A categoria não existe mais. Reabra a página.')
        if esperada != familia_exibida(tipo, row['familia']):
            raise ValidationError('A família foi alterada por outra pessoa. Reabra a página antes de salvar.')
        # Reutiliza a grafia de uma família já cadastrada, evitando duplicatas
        # visuais como "Lixadeiras" e "lixadeiras".
        for registro in catalogo(conn):
            existente = familia_exibida(registro['nome'], registro['familia'])
            if familia and normalizar(existente) == normalizar(familia):
                familia = existente
                break
        conn.execute('UPDATE categorias_ferramenta SET familia=? WHERE nome=?', (familia, tipo))


def agrupar_lotes(conn, lotes, somente_ativas=False):
    """Agrupa a seleção visual sem alterar os itens ou as contagens originais."""
    categorias = catalogo(conn)
    exatos = {r['nome']: familia_exibida(r['nome'], r['familia']) for r in categorias}
    alternativas = {}
    for tipo, familia in exatos.items():
        alternativas.setdefault(normalizar(tipo), set()).add(familia)
    for lote in lotes:
        grupos = {}
        for item in lote['itens']:
            if somente_ativas and item['status'] != 'Ativa':
                continue
            descricao = item['ferramenta_desc']
            # A descrição é o snapshot "tipo número" da retirada. Não consultamos
            # o tipo atual: uma edição ou exclusão não rebatiza o histórico.
            partes = re.fullmatch(r'(.+?)\s+([0-9]+)', descricao)
            tipo = partes[1] if partes else descricao
            numero = int(partes[2]) if partes else 0
            candidatas = alternativas.get(normalizar(tipo), set())
            familia = exatos.get(tipo)
            if familia is None:
                familia = next(iter(candidatas)) if len(candidatas) == 1 else familia_exibida(tipo)
            grupo = grupos.setdefault(familia, {'nome': familia, 'itens': [], 'em_campo': 0,
                'devolvidos': 0, 'a_conferir': 0, 'pendencias': 0, 'encontrado': False})
            grupo['itens'].append((normalizar(tipo), numero, item['mov_id'], item))
            grupo['em_campo'] += item['status'] == 'Ativa'
            grupo['devolvidos'] += item['status'] == 'Concluída'
            grupo['a_conferir'] += item['status'] == 'A conferir'
            grupo['pendencias'] += bool(item['nao_devolvida'])
            grupo['encontrado'] |= bool(item.get('encontrada_na_busca'))
        lote['grupos_ferramentas'] = sorted(grupos.values(), key=lambda g: (-len(g['itens']), normalizar(g['nome'])))
        for grupo in lote['grupos_ferramentas']:
            grupo['itens'] = [entry[-1] for entry in sorted(grupo['itens'], key=lambda entry: entry[:3])]
            grupo['total'] = len(grupo['itens'])
    return lotes
