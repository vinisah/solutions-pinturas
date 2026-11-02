import pytest
import database as db
import routes.epi as epi
from tests.test_feat_obra_epi_pdf import _ins_estoque, _ins_func

@pytest.fixture
def entrega(client):
    conn=db.get_conn()
    try:
        fid=_ins_func(conn,'Conferência fictícia EPI')
        eid=_ins_estoque(conn,produto='EPI fictício',epi=1,ca='12345')
        conn.commit()
        ok,_=db.registrar_saida_estoque(conn,eid,1.5,'Entrega fictícia','','Conferente',funcionario_id=fid)
        assert ok
        conn.execute("UPDATE estoque_movimentos SET timestamp='2026-09-18T12:34:00' WHERE estoque_id=?",(eid,))
        conn.commit()
        return fid,eid
    finally:
        conn.close()

def test_ficha_html_quantidade_brasileira(client,entrega):
    fid,_=entrega
    html=client.get(f'/epi/ficha/{fid}').get_data(as_text=True)
    assert '1,50 UN' in html

def test_ficha_pdf_data_quantidade_brasileira(client,entrega,monkeypatch):
    fid,_=entrega
    payload={}
    def capturar(**dados):
        payload.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr(epi,'build_nf_pdf',capturar)
    assert client.get(f'/epi/ficha/{fid}/pdf').status_code==200
    assert payload['linhas'][0][0]=='18/09/2026'
    assert payload['linhas'][0][3]=='1,50 UN'

def test_ficha_preserva_unidade_da_entrega(client,entrega):
    fid,eid=entrega
    conn=db.get_conn()
    try:
        conn.execute("UPDATE estoque SET unidade='CX' WHERE id=?",(eid,))
        conn.commit()
        entregue=db.get_epi_entregas(conn,fid)[0]
        assert entregue['unidade']=='UN'
    finally:
        conn.close()

def test_lista_epi_data_brasileira(client,entrega):
    html=client.get('/epi').get_data(as_text=True)
    assert '18/09/2026 12:34' in html

@pytest.mark.parametrize('quantidade',[None,'ilegível'])
def test_pdf_epi_dado_legado_nao_vira_zero_ou_erro(client,entrega,monkeypatch,quantidade):
    fid,eid=entrega
    conn=db.get_conn()
    try:
        conn.execute('UPDATE estoque_movimentos SET quantidade=? WHERE estoque_id=?',(quantidade,eid))
        conn.commit()
    finally:
        conn.close()
    payload={}
    def capturar(**dados):
        payload.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr(epi,'build_nf_pdf',capturar)
    assert client.get(f'/epi/ficha/{fid}/pdf').status_code==200
    assert 'A conferir' in payload['linhas'][0][3]
