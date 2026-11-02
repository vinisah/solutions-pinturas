import pytest
import database as db
from services.custos import periodo,no_periodo
from tests.test_custo_unidade_historica import preparar


@pytest.mark.parametrize('inicio,fim',[('31/02/2026',''),('2026-09-20','2026-09-18'),('texto','')])
def test_periodo_invalido_recusado(inicio,fim):
    with pytest.raises(db.ValidationError):
        periodo(inicio,fim)


def test_dias_inclusivos_e_fuso_brasileiro():
    assert periodo('18/09/2026','19/09/2026')==('2026-09-18','2026-09-19')
    assert no_periodo('2026-09-19T23:59:59','2026-09-18','2026-09-19')
    assert no_periodo('2026-09-20T02:59:59Z','2026-09-18','2026-09-19')
    assert not no_periodo('2026-09-20T03:00:00Z','2026-09-18','2026-09-19')
    assert not no_periodo('2026-02-31','2026-01-01','2026-12-31')
    assert not no_periodo(None,'2026-01-01','')
    assert no_periodo(None,'','')


def test_mesmo_periodo_lista_detalhe_pdf(client,monkeypatch):
    conn = db.get_conn()
    try:
        eid,oid = preparar(conn)
        conn.execute("UPDATE estoque_movimentos SET timestamp='2026-09-19T02:59:59Z' WHERE obra_id=?",(oid,))
        conn.commit()
        ok,_ = db.registrar_saida_estoque(conn,eid,2,'Teste','','Conferente',obra_id=oid)
        assert ok
        conn.execute("UPDATE estoque_movimentos SET timestamp='2026-09-19T00:00:00' WHERE id=(SELECT MAX(id) FROM estoque_movimentos)")
        conn.commit()
        itens=db.get_custo_obra(conn,oid,'18/09/2026','18/09/2026')
        obras=db.get_custo_por_obra(conn,'18/09/2026','18/09/2026')
        assert len(itens)==1 and itens[0]['valor_total']==15
        assert next(o for o in obras if o['obra_id']==oid)['total']==15
    finally:
        conn.close()
    query='?inicio=2026-09-18&fim=2026-09-18'
    html=client.get('/centro-custo'+query).get_data(as_text=True)
    assert 'De 18/09/2026 até 18/09/2026' in html
    assert f'/centro-custo/{oid}?inicio=2026-09-18&amp;fim=2026-09-18' in html
    html=client.get(f'/centro-custo/{oid}'+query).get_data(as_text=True)
    assert f'/centro-custo/{oid}/pdf?inicio=2026-09-18&amp;fim=2026-09-18' in html
    recebido={}
    def construir(**dados):
        recebido.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr('routes.centro_custo.build_nf_pdf',construir)
    assert client.get(f'/centro-custo/{oid}/pdf'+query).status_code==200
    assert len(recebido['linhas'])==1
    assert recebido['linhas'][0][0]=='18/09/2026'
    assert 'De 18/09/2026 até 18/09/2026' in recebido['dest_linhas']


@pytest.mark.parametrize('caminho',['/centro-custo','/centro-custo/1','/centro-custo/1/pdf'])
def test_http_periodo_invalido_nao_mostra_relatorio_sem_filtro(client,caminho):
    resposta=client.get(caminho+'?inicio=31/02/2026')
    assert resposta.status_code==400
    assert 'Nenhum relatório foi calculado com esse período.' in resposta.get_data(as_text=True)
