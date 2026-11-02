import pytest
import database as db
from services.custos import pagina_obra
from tests.test_feat_obra_epi_pdf import _ins_estoque,_ins_obra


def preparar(conn):
    eid=_ins_estoque(conn)
    oid=_ins_obra(conn)
    conn.executemany('''INSERT INTO estoque_movimentos
        (estoque_id,obra_id,produto,tipo,quantidade,valor_unit,valor_total,timestamp,unidade_snapshot)
        VALUES (?,? ,?,'Saída',1,1,?,'2026-09-18T12:00:00','UN')''',
        [(eid,oid,f'Lançamento {n:02d}',None if n==0 else 1) for n in range(55)])
    conn.commit()
    return oid


def test_paginacao_sem_repetir_e_total_integral(conn):
    oid=preparar(conn)
    primeira,resumo,mais=pagina_obra(conn,oid,'2026-09-18','2026-09-18')
    assert mais and len(primeira)==50
    assert resumo==dict(total=54,a_conferir=1,n_movimentos=55)
    segunda,outro,mais=pagina_obra(conn,oid,'2026-09-18','2026-09-18',primeira[-1]['id'])
    assert not mais and len(segunda)==5
    assert outro==resumo
    assert not {m['id'] for m in primeira}&{m['id'] for m in segunda}
    assert segunda[-1]['custo_a_conferir']


@pytest.mark.parametrize('cursor',['', '-1','x','9999999999999999999999','1.5'])
def test_cursor_invalido(conn,cursor):
    with pytest.raises(db.ValidationError,match='Página inválida'):
        pagina_obra(conn,1,antes=cursor)


def test_interface_preserva_periodo_e_pdf_completo(client,monkeypatch):
    conn=db.get_conn()
    try:
        oid=preparar(conn)
    finally:
        conn.close()
    query='?inicio=2026-09-18&fim=2026-09-18'
    html=client.get(f'/centro-custo/{oid}'+query).get_data(as_text=True)
    assert '50 lançamento(s) nesta página · 55 no período' in html
    assert 'Lançamentos anteriores' in html and 'fim=2026-09-18&amp;antes=' in html
    assert '1 lançamento(s) a conferir.' in html
    recebido={}
    def construir(**dados):
        recebido.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr('routes.centro_custo.build_nf_pdf',construir)
    assert client.get(f'/centro-custo/{oid}/pdf'+query+'&antes=1').status_code==200
    assert len(recebido['linhas'])==55
    resposta=client.get(f'/centro-custo/{oid}'+query+'&antes=invalido')
    assert resposta.status_code==302
    assert 'inicio=2026-09-18' in resposta.location and 'antes=' not in resposta.location
