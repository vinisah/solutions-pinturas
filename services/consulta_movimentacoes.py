"""Busca e paginação de retiradas completas, sem carregar todo o histórico."""
import re
import unicodedata


def normalizar(texto):
    return ''.join(c for c in unicodedata.normalize('NFD', (texto or '').casefold())
                   if unicodedata.category(c) != 'Mn')


def corresponde(descricao, filtro):
    if not filtro.strip():
        return True
    termos = re.findall(r'[^\W\d_]+|\d+', normalizar(filtro))
    descricao = normalizar(descricao)
    numeros = re.findall(r'\d+', descricao)
    return bool(termos) and all(t in numeros if t.isdigit() else t in descricao for t in termos)


def listar(conn, status, filtro='', antes=None, tamanho=50):
    propria = not conn.in_transaction
    if propria:
        conn.execute('BEGIN')
    try:
        return _listar(conn, status, filtro, antes, tamanho)
    finally:
        if propria:
            conn.rollback()  # Encerra somente a transação de leitura desta consulta.


def _listar(conn, status, filtro, antes, tamanho):
    import database as db
    conn.create_function('ferramenta_corresponde', 1, lambda nome: int(corresponde(nome, filtro)))
    # A chave e a precedência de situações correspondem a _montar_lotes.
    base = """WITH movimentos AS (
        SELECT *, COALESCE(NULLIF(lote_id,''),'single-' || id) AS chave,
               CASE WHEN status IN ('Ativa','Concluída') THEN status
                    ELSE 'A conferir' END AS situacao
        FROM movimentacoes WHERE status IS NULL OR status!='Corrigida'
    ), grupos AS (
        SELECT chave, MAX(id) AS recente,
               MAX(situacao='Ativa') AS ativo,
               MAX(situacao='A conferir') AS incerto,
               MAX(situacao=:status AND ferramenta_corresponde(ferramenta_desc)) AS encontrado
        FROM movimentos GROUP BY chave
    ), elegiveis AS (
        SELECT * FROM grupos WHERE
            ((:status='Ativa' AND ativo=1) OR
             (:status='Concluída' AND ativo=0 AND incerto=0) OR
             (:status='A conferir' AND incerto=1))
    ) """
    params = {'status':status, 'antes':antes, 'limite':tamanho+1}
    grupos = conn.execute(base + """SELECT chave,recente FROM elegiveis
        WHERE encontrado=1 AND (:antes IS NULL OR recente<:antes)
        ORDER BY recente DESC LIMIT :limite""", params).fetchall()
    mais = len(grupos) > tamanho
    grupos = grupos[:tamanho]
    # Até 50 retiradas completas; inclui linhas corrigidas para conservar
    # o identificador original mostrado ao usuário.
    lotes = []
    if grupos:
        chaves = [r['chave'] for r in grupos]
        placeholders = ','.join('?' for _ in chaves)
        rows = db.rows_to_dict(conn.execute(f"""SELECT * FROM movimentacoes
            WHERE COALESCE(NULLIF(lote_id,''),'single-' || id) IN ({placeholders})
            ORDER BY id DESC""", chaves).fetchall())
        montados = {l['lote_id']:l for l in db._montar_lotes(rows, status)}
        lotes = [montados[chave] for chave in chaves]
        for lote in lotes:
            for item in lote['itens']:
                item['encontrada_na_busca'] = bool(filtro) and item['status']==status and corresponde(item['ferramenta_desc'], filtro)
    # Sugestões são auxiliares e limitadas; a busca pesquisa todo o histórico.
    sugestoes = [r[0] for r in conn.execute(base + """SELECT DISTINCT
        COALESCE(NULLIF(m.ferramenta_desc,''),'Não informado') AS nome
        FROM movimentos m JOIN elegiveis e ON e.chave=m.chave
        WHERE m.situacao=:status ORDER BY nome LIMIT 200""", params)]
    from services.familias_ferramentas import agrupar_lotes
    agrupar_lotes(conn, lotes, somente_ativas=status == 'Ativa')
    return lotes, sugestoes, grupos[-1]['recente'] if mais else None
