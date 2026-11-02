import pytest
import database as db
from tests.forms import post_form
from tests.test_diario import _obra, _func, _diario_completo


@pytest.mark.parametrize('valor',['abc','NaN','Infinity','-1','100,01',True])
def test_percentual_invalido_preserva_servicos_anteriores(conn,valor):
    did=_diario_completo(conn,_obra(conn),_func(conn))
    before=db.get_diario(conn,did)
    with pytest.raises(db.ValidationError,match='Percentual'):
        db.replace_diario_filhos(conn,did,[{'descricao':'Novo serviço','percentual':valor}],[],[],[])
    assert db.get_diario(conn,did)==before


def test_percentual_invalido_permanece_no_formulario_sem_criar(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        response=post_form(client,'/diarios/novo',data={'obra_id':str(oid),'data':'2026-09-18',
            'serv_desc':'Pintura digitada','serv_local':'Bloco A','serv_pct':'125,5','serv_obs':'Observação digitada'})
        html=response.get_data(as_text=True)
        assert response.status_code==200
        for texto in ['125,5','Pintura digitada','Observação digitada','entre 0 e 100']:
            assert texto in html
        assert not conn.execute('SELECT 1 FROM diarios WHERE obra_id=?',(oid,)).fetchone()
    finally:
        conn.close()


def test_linha_incompleta_nao_e_descartada(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        response=post_form(client,'/diarios/novo',data={'obra_id':str(oid),'data':'2026-09-18',
            'serv_desc':['Primeiro serviço','Segundo serviço'],'serv_local':['Local A'],
            'serv_pct':['10','20'],'serv_obs':['Obs A','Obs B']})
        html=response.get_data(as_text=True)
        assert response.status_code==200 and 'linha incompleta' in html
        assert 'Segundo serviço' in html and 'Obs B' in html
        assert not conn.execute('SELECT 1 FROM diarios WHERE obra_id=?',(oid,)).fetchone()
    finally:
        conn.close()
