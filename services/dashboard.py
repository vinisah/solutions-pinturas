"""Resumo executivo somente de leitura, respeitando o acesso de cada módulo."""
from collections import defaultdict
from datetime import datetime

import database as db
from brasil import FUSO, data_iso, hoje_br
from .consulta_movimentacoes import normalizar
from .estatisticas import movimentacoes_mensais


def instante(valor):
    """Datas antigas não ganham horário ou devolução por suposição."""
    if not valor:
        return None
    try:
        result = datetime.fromisoformat(str(valor).strip().replace('Z', '+00:00'))
    except (ValueError, TypeError):
        try:
            result = datetime.fromisoformat(data_iso(valor))
        except (ValueError, TypeError, OverflowError):
            return None
    try:
        return (result.replace(tzinfo=FUSO) if result.tzinfo is None else result.astimezone(FUSO))
    except (ValueError, OverflowError):
        return None


def distribuicao_ativa(conn, limite=5):
    rows = conn.execute('''SELECT m.id,m.ferramenta_id,m.destino,
        f.id AS cadastro_id,f.status AS ferramenta_status
        FROM movimentacoes m LEFT JOIN ferramentas f ON f.id=m.ferramenta_id
        WHERE m.status='Ativa' ORDER BY m.id DESC''').fetchall()
    ferramentas, invalidos = defaultdict(list), 0
    for r in rows:
        if r['cadastro_id'] is None or r['ferramenta_status'] != 'Em Uso':
            invalidos += 1
        else:
            ferramentas[r['ferramenta_id']].append(r)
    grupos, duplicadas = {}, 0
    for registros in ferramentas.values():
        destinos = {}
        for r in registros:
            nome = ' '.join((r['destino'] or '').split()) or 'Destino não informado'
            chave = ('local', normalizar(nome))
            destinos[chave] = nome
        if len(registros) > 1:
            duplicadas += 1
        if len(destinos) > 1:
            chave, nome = ('conferir', 0), 'Destino a conferir'
        else:
            chave, nome = next(iter(destinos.items()))
        if chave not in grupos:
            grupos[chave] = {'nome':nome, 'quantidade':0}
        grupos[chave]['quantidade'] += 1
    lista = sorted(grupos.values(), key=lambda r:(-r['quantidade'], normalizar(r['nome'])))
    if len(lista) > limite:
        lista = lista[:limite-1] + [{'nome':'Demais destinos', 'quantidade':sum(r['quantidade'] for r in lista[limite-1:])}]
    maior = max((r['quantidade'] for r in lista), default=1)
    for r in lista:
        r['percentual'] = round(100*r['quantidade']/maior, 2)
    sem_retirada = conn.execute('''SELECT COUNT(*) FROM ferramentas f WHERE f.status='Em Uso'
        AND NOT EXISTS(SELECT 1 FROM movimentacoes m WHERE m.ferramenta_id=f.id AND m.status='Ativa')''').fetchone()[0]
    return {'destinos':lista, 'total':len(ferramentas), 'duplicadas':duplicadas,
            'registros_inconsistentes':invalidos, 'sem_retirada':sem_retirada}


def atividade_recente(conn, limite=5):
    def ordenar(value):
        parsed = instante(value)
        return parsed.isoformat() if parsed else None
    conn.create_function('dashboard_instante', 1, ordenar)
    rows = conn.execute('''WITH eventos AS (
        SELECT id,ferramenta_desc,origem,destino,responsavel_nome,data AS momento,
               'Saída' AS evento FROM movimentacoes WHERE status IN ('Ativa','Concluída')
        UNION ALL
        SELECT id,ferramenta_desc,origem,destino,responsavel_nome,devolvido_em AS momento,
               'Devolução' AS evento FROM movimentacoes WHERE status='Concluída'
    ) SELECT * FROM eventos WHERE dashboard_instante(momento) IS NOT NULL
      ORDER BY dashboard_instante(momento) DESC,id DESC,evento LIMIT ?''', (limite,)).fetchall()
    result = []
    for r in rows:
        row = dict(r)
        moment = instante(row['momento'])
        # Uma data sem horário continua sendo exibida somente como data.
        row['quando'] = moment.strftime('%d/%m/%Y %H:%M' if ':' in str(row['momento']) else '%d/%m/%Y')
        row['local'] = (row['origem'] if row['evento'] == 'Devolução' else row['destino']) or 'Destino não informado'
        row['contexto'] = ('Retorno de ' + (row['destino'] or 'local não informado')) if row['evento'] == 'Devolução' else ('Saída de ' + (row['origem'] or 'local não informado'))
        result.append(row)
    return result


def montar(conn, can):
    propria = not conn.in_transaction
    if propria:
        conn.execute('BEGIN')
    try:
        return _montar(conn, can)
    finally:
        if propria:
            conn.rollback()  # Encerra a mesma fotografia de leitura de todo o painel.


def _montar(conn, can):
    today = hoje_br()
    raw = db.get_dashboard_stats(conn)
    stats = {}
    for permission, keys in (
        ('ferramentas.ver', ('total_ferramentas','ferramentas_disponiveis','ferramentas_em_uso','ferramentas_manut','ferramentas_para_pecas')),
        ('obras.ver', ('total_obras','obras_ativas')),
    ):
        if can(permission):
            stats.update({k:raw[k] for k in keys})
    result = {'stats':stats, 'ano':today.year, 'data':today.strftime('%d/%m/%Y'),
              'distribuicao':None, 'atividade':[], 'meses':None, 'retornos_sem_data':0,
              'manutencao':None, 'financeiro':None, 'reposicao':None, 'epi_pendentes':None}
    if can('movimentacoes.ver'):
        result['distribuicao'] = distribuicao_ativa(conn)
        result['atividade'] = atividade_recente(conn)
        meses, result['retornos_sem_data'] = movimentacoes_mensais(conn, today.year)
        maior = max((max(m['saidas'],m['retornos']) for m in meses), default=0) or 1
        nomes = ('Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez')
        result['meses'] = [{**m,'nome':nomes[m['mes']-1],
            'altura_saida':round(100*m['saidas']/maior,2),
            'altura_retorno':round(100*m['retornos']/maior,2)} for m in meses]
    if can('manutencoes.ver'):
        abertas = conn.execute("SELECT data_entrada FROM manutencoes WHERE status='Em Manutenção'").fetchall()
        result['manutencao'] = {'abertas':len(abertas), 'atrasadas':sum(
            (today-parsed.date()).days > 15 for r in abertas if (parsed:=instante(r['data_entrada'])))}
        if can('manutencoes.financeiro'):
            result['financeiro'] = db.get_dashboard_manutencao(conn, today.year)
    if can('estoque.ver'):
        from .consulta_estoque import listar
        from .epi import entregas
        result['reposicao'] = [
            {'titulo':titulo, 'endpoint':endpoint, 'quantidade':listar(conn,tipo)['contagens']['critico']}
            for titulo, endpoint, tipo in (('Estoque','estoque','Estoque'),('EPI','estoque_epis','EPI'),
                                          ('Uniformes','estoque_uniformes','Uniforme'))]
        result['epi_pendentes'] = sum(e['documento_status']=='Pendente' for e in entregas(conn))
    return result
