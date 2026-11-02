import database as db
from tests.test_feat_obra_epi_pdf import _ins_estoque,_ins_obra


def preparar(conn):
    eid = _ins_estoque(conn)
    oid = _ins_obra(conn)
    conn.execute("UPDATE estoque SET unidade='L' WHERE id=?",(eid,))
    conn.commit()
    ok,_ = db.registrar_saida_estoque(conn,eid,1.5,'Teste','','Conferente',obra_id=oid)
    assert ok
    conn.execute("UPDATE estoque SET unidade='CX' WHERE id=?",(eid,))
    conn.commit()
    return eid,oid


def test_unidade_historica_nao_muda_com_cadastro(conn):
    eid,oid = preparar(conn)
    movimento = db.get_custo_obra(conn,oid)[0]
    assert movimento['unidade']=='L'
    assert movimento['valor_total']==15
    conn.execute('UPDATE estoque_movimentos SET unidade_snapshot=NULL WHERE id=?',(movimento['id'],))
    conn.commit()
    assert db.get_custo_obra(conn,oid)[0]['unidade']=='Não registrada'


def test_tela_exibe_numero_br_e_escopo(client):
    conn = db.get_conn()
    try:
        _,oid = preparar(conn)
    finally:
        conn.close()
    html = client.get(f'/centro-custo/{oid}').get_data(as_text=True)
    assert '1,50 L' in html
    assert 'Devoluções não são descontadas' in html


def test_pdf_recebe_dados_br_e_unidade_historica(client,monkeypatch):
    conn = db.get_conn()
    try:
        _,oid = preparar(conn)
        conn.execute("UPDATE estoque_movimentos SET timestamp='2026-09-18 12:00:00' WHERE obra_id=?",(oid,))
        conn.commit()
    finally:
        conn.close()
    recebido = {}
    def construir(**dados):
        recebido.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr('routes.centro_custo.build_nf_pdf',construir)
    assert client.get(f'/centro-custo/{oid}/pdf').status_code==200
    assert recebido['linhas'][0][0]=='18/09/2026'
    assert recebido['linhas'][0][2]=='1,50 L'
    assert recebido['total'][0]=='Total das saídas'
    assert 'sem descontar devoluções' in recebido['rodape']
