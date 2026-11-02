import pytest
import database as db
from services.consulta_movimentacoes import listar


def inserir(conn, nome, status, lote=None):
    return conn.execute("INSERT INTO movimentacoes(ferramenta_desc,status,lote_id,origem,destino,data) VALUES (?,?,?,'Depósito','Obra fictícia','2026-09-18')",
                        (nome,status,lote)).lastrowid


def test_paginas_preservam_lote_grande_e_busca_antiga(conn):
    conn.execute('DELETE FROM movimentacoes')
    antigo = inserir(conn, 'Furadéira 1', 'Ativa', 'grande')
    for n in range(65):
        inserir(conn, f'Ferramenta {n}', 'Concluída', 'grande')
    for n in range(55):
        inserir(conn, f'Outro {n}', 'Ativa')
    pagina, _, cursor = listar(conn, 'Ativa')
    assert len(pagina)==50 and cursor
    segunda, _, fim = listar(conn, 'Ativa', antes=cursor)
    assert len(segunda)==6 and fim is None
    lote = next(l for l in segunda if l['lote_id']=='grande')
    assert lote['total']==66 and lote['id_exibicao']==antigo
    assert len({l['lote_id'] for l in pagina+segunda})==56
    encontrados, _, _ = listar(conn,'Ativa','furadeira 1')
    assert len(encontrados)==1 and encontrados[0]['total']==66
    assert encontrados[0]['itens'][-1]['encontrada_na_busca']


def test_paginacao_equivale_ao_agrupamento_com_situacoes_mistas(conn):
    conn.execute('DELETE FROM movimentacoes')
    for lote, situacoes in [('misto',['Corrigida','Ativa',None,'Concluída']),
                             ('incerto',['Legado','Concluída']),
                             ('fim',['Corrigida','Concluída']),
                             ('anulado',['Corrigida'])]:
        for status in situacoes:
            inserir(conn,'Teste 1',status,lote)
    inserir(conn,'Avulsa',None,'')
    for status in ('Ativa','Concluída','A conferir'):
        esperado = db.get_lotes(conn,status,limit=None)
        paginas=[]; cursor=None
        while True:
            lotes,_,cursor = listar(conn,status,antes=cursor,tamanho=1)
            paginas.extend(lotes)
            if cursor is None: break
        assert [(l['lote_id'],l['mov_ids'],l['id_exibicao']) for l in paginas]==[
            (l['lote_id'],l['mov_ids'],l['id_exibicao']) for l in esperado]


@pytest.mark.parametrize('cursor',['0','-1','abc','１','9223372036854775808'])
def test_cursor_invalido_rejeitado(client,cursor):
    assert client.get('/movimentacoes',query_string={'antes':cursor}).status_code==400


def test_proxima_pagina_preserva_busca_e_situacao(client):
    conn=db.get_conn()
    try:
        conn.execute('DELETE FROM movimentacoes')
        for n in range(51): inserir(conn,'Escada 1','Concluída')
        conn.commit()
    finally: conn.close()
    html=client.get('/movimentacoes?status=Conclu%C3%ADda&filtro=escada').get_data(as_text=True)
    assert 'Próximas retiradas' in html and 'antes=' in html
    assert 'filtro=escada' in html and 'Até 50 retiradas completas' in html
