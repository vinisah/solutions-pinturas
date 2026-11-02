"""Leitura de valores históricos sem transformar dados ausentes em custo zero."""
from decimal import Decimal, ROUND_HALF_UP
from brasil import parse_numero, data_iso, data_br, FUSO
from datetime import datetime
from exceptions import ValidationError


def periodo(inicio='', fim=''):
    try:
        inicio = data_iso(inicio,campo='Data inicial')
        fim = data_iso(fim,campo='Data final')
    except ValueError as error:
        raise ValidationError(str(error)) from None
    if inicio and fim and inicio > fim:
        raise ValidationError('A data inicial não pode ser posterior à data final.')
    return inicio,fim


def descricao_periodo(inicio, fim):
    if not inicio and not fim:
        return 'Todo o histórico disponível'
    return f"De {data_br(inicio) if inicio else 'início do histórico'} até {data_br(fim) if fim else 'último registro'}"


def data_movimento(timestamp):
    try:
        data = datetime.fromisoformat(str(timestamp).replace('Z','+00:00'))
        if data.tzinfo:
            data = data.astimezone(FUSO)
        return data.date().isoformat()
    except (ValueError,TypeError,OverflowError):
        return ''


def no_periodo(timestamp,inicio,fim):
    if not inicio and not fim:
        return True
    dia = data_movimento(timestamp)
    if not dia:
        return False
    return (not inicio or dia >= inicio) and (not fim or dia <= fim)


def valor_legivel(valor):
    try:
        numero = parse_numero(valor)
        if 0 <= numero <= 1_000_000_000_000:
            return Decimal(str(numero))
    except ValueError:
        pass
    return None


def total_item_estoque(quantidade, preco):
    """Total monetário por item, compartilhado pela tela e pela exportação."""
    quantidade, preco = valor_legivel(quantidade), valor_legivel(preco)
    if quantidade is None or preco is None:
        return None
    return (quantidade * preco).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def conferir_movimento(movimento):
    resultado = dict(movimento)
    for campo in ('quantidade','valor_unit','valor_total'):
        resultado[campo+'_numero'] = valor_legivel(resultado.get(campo))
    qtd,unit,total = (resultado[c+'_numero'] for c in ('quantidade','valor_unit','valor_total'))
    motivo = ''
    if qtd is None or unit is None or total is None:
        motivo = 'Quantidade ou custo ausente, inválido ou fora do limite de conferência.'
    elif qtd <= 0:
        motivo = 'Quantidade de saída deve ser maior que zero.'
    elif abs(qtd*unit-total) > Decimal('0.01000001'):
        motivo = 'Total registrado difere da quantidade multiplicada pelo valor unitário.'
    resultado['custo_a_conferir'] = bool(motivo)
    resultado['custo_observacao'] = motivo
    return resultado


def resumir(movimentos):
    return {
        'total':sum((m['valor_total_numero'] for m in movimentos if not m['custo_a_conferir']),Decimal(0)),
        'a_conferir':sum(bool(m['custo_a_conferir']) for m in movimentos),
    }


def pagina_obra(conn,obra_id,inicio='',fim='',antes=None):
    """Percorre o período para totalizar, mantendo no máximo 51 linhas em memória."""
    inicio,fim = periodo(inicio,fim)
    if antes is not None:
        texto = str(antes)
        if (not texto.isascii() or not texto.isdecimal() or len(texto)>19
                or not 0<int(texto)<=9223372036854775807):
            raise ValidationError('Página inválida. Reabra a primeira página do período.')
        antes = int(texto)
    pagina = []
    resumo = {'total':Decimal(0),'a_conferir':0,'n_movimentos':0}
    rows = conn.execute('''SELECT m.*,COALESCE(NULLIF(TRIM(m.unidade_snapshot),''),'Não registrada') AS unidade
        FROM estoque_movimentos m WHERE m.obra_id=? AND m.tipo='Saída' ORDER BY m.id DESC''',(obra_id,))
    for row in rows:
        if not no_periodo(row['timestamp'],inicio,fim):
            continue
        movimento = conferir_movimento(row)
        resumo['n_movimentos'] += 1
        if movimento['custo_a_conferir']:
            resumo['a_conferir'] += 1
        else:
            resumo['total'] += movimento['valor_total_numero']
        if (antes is None or movimento['id']<antes) and len(pagina)<51:
            pagina.append(movimento)
    return pagina[:50],resumo,len(pagina)>50


def por_obra(conn,inicio='',fim=''):
    inicio,fim = periodo(inicio,fim)
    obras = {}
    rows = conn.execute('''SELECT m.*,o.nome AS obra_nome,o.status AS obra_status
        FROM estoque_movimentos m JOIN obras o ON o.id=m.obra_id WHERE m.tipo='Saída' ''')
    for row in rows:
        if not no_periodo(row['timestamp'],inicio,fim):
            continue
        m = conferir_movimento(row)
        obra = obras.setdefault(m['obra_id'],{'obra_id':m['obra_id'],'obra_nome':m['obra_nome'],
            'obra_status':m['obra_status'],'n_movimentos':0,'a_conferir':0,'total':Decimal(0)})
        obra['n_movimentos'] += 1
        if m['custo_a_conferir']:
            obra['a_conferir'] += 1
        else:
            obra['total'] += m['valor_total_numero']
    return sorted(obras.values(),key=lambda o:(-o['total'],o['obra_nome']))
