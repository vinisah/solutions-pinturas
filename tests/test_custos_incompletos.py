from decimal import Decimal
import pytest
import database as db
from services.custos import conferir_movimento,resumir
from tests.test_custo_unidade_historica import preparar


@pytest.mark.parametrize('valor',[None,'','inválido',-1,'NaN','Infinity',True,1e20])
def test_custo_invalido_nao_vira_zero(valor):
    m = conferir_movimento({'quantidade':1,'valor_unit':valor,'valor_total':0})
    assert m['custo_a_conferir']
    assert m['valor_unit_numero'] is None
    assert resumir([m])=={'total':Decimal(0),'a_conferir':1}


def test_zero_explicito_e_numeros_br_sao_validos():
    itens = [conferir_movimento({'quantidade':'1,5','valor_unit':'10,00','valor_total':'15,00'}),
             conferir_movimento({'quantidade':1,'valor_unit':0,'valor_total':0})]
    assert resumir(itens)=={'total':Decimal('15'),'a_conferir':0}


def test_total_inconsistente_fica_fora_do_subtotal():
    m = conferir_movimento({'quantidade':2,'valor_unit':10,'valor_total':30})
    assert m['custo_a_conferir']
    assert 'difere' in m['custo_observacao']
    assert m['valor_total']==30


def test_lista_detalhe_e_pdf_sinalizam_custo_incompleto(client,monkeypatch):
    conn = db.get_conn()
    try:
        _,oid = preparar(conn)
        conn.execute('UPDATE estoque_movimentos SET valor_total=NULL WHERE obra_id=?',(oid,))
        conn.commit()
        obra = next(o for o in db.get_custo_por_obra(conn) if o['obra_id']==oid)
        assert obra['a_conferir']==1 and obra['total']==0
        assert db.get_custo_obra(conn,oid)[0]['custo_a_conferir']
    finally:
        conn.close()
    html = client.get('/centro-custo').get_data(as_text=True)
    assert 'O valor exibido não representa o total completo.' in html
    html = client.get(f'/centro-custo/{oid}').get_data(as_text=True)
    assert '1 lançamento(s) a conferir.' in html
    recebido = {}
    def construir(**dados):
        recebido.update(dados)
        return b'%PDF-demo'
    monkeypatch.setattr('routes.centro_custo.build_nf_pdf',construir)
    assert client.get(f'/centro-custo/{oid}/pdf').status_code==200
    assert recebido['total'][0]=='Subtotal conferível'
    assert recebido['linhas'][0][-1]=='A conferir'
    assert '[A conferir]' in recebido['linhas'][0][1]
    assert '1 lançamento(s) a conferir' in recebido['rodape']
