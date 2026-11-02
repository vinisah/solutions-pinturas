import pytest
import database as db
from tests.test_diario import _obra


@pytest.mark.parametrize('alteracao', [
    {'obra_id':'9223372036854775808'}, {'setor_id':'abc'}, {'equipe_id':True},
    {'data':''}, {'data':'31/02/2026'}, {'hora_inicio':'24:00'}, {'hora_fim':'12:90'},
    {'clima':'qualquer'}, {'status_area':'qualquer'}, {'dds':'talvez'},
    {'epis':'talvez'}, {'resumo':'x'*5001}])
def test_cabecalho_invalido_recusa_sem_alteracao(conn,alteracao):
    oid=_obra(conn)
    dados={'obra_id':oid,'data':'2026-09-18'}
    did=db.create_diario(conn,dados,'Conferente')
    before=db.get_diario(conn,did)
    with pytest.raises(db.ValidationError):
        db.update_diario(conn,did,{**dados,**alteracao})
    assert db.get_diario(conn,did)==before


def test_data_brasileira_e_respostas_seguranca(conn):
    oid=_obra(conn)
    did=db.create_diario(conn,{'obra_id':oid,'data':'18/09/2026','dds':'0','epis':'1',
        'hora_inicio':'22:00','hora_fim':'06:00'},'Conferente')
    d=db.get_diario(conn,did)
    assert d['data']=='2026-09-18' and d['dds']==0 and d['epis']==1
    assert d['hora_inicio']=='22:00' and d['hora_fim']=='06:00'


def test_edicao_recusa_setor_de_outra_obra(conn):
    oid,outra=_obra(conn,'Obra A'),_obra(conn,'Obra B')
    sid=db.insert_setor(conn,outra,{'nome':'Setor B'})
    did=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    with pytest.raises(db.ValidationError,match='pertencente'):
        db.update_diario(conn,did,{'obra_id':oid,'data':'2026-09-18','setor_id':sid})
    assert db.get_diario(conn,did)['setor_id'] is None


def test_equipe_inativa_existente_pode_ser_preservada(conn):
    oid=_obra(conn)
    eid=db.insert_equipe(conn,{'nome':'Equipe histórica'})
    dados={'obra_id':oid,'data':'2026-09-18','equipe_id':eid}
    did=db.create_diario(conn,dados,'Conferente')
    db.update_equipe(conn,eid,{'ativo':0})
    db.update_diario(conn,did,{**dados,'resumo':'Texto atualizado'})
    assert db.get_diario(conn,did)['equipe_id']==eid
    with pytest.raises(db.ValidationError,match='ativa'):
        db.create_diario(conn,dados,'Conferente')


def test_formulario_mostra_equipe_inativa_vinculada(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        eid=db.insert_equipe(conn,{'nome':'Equipe preservada no diário'})
        did=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18','equipe_id':eid},'Conferente')
        db.update_equipe(conn,eid,{'ativo':0})
        html=client.get(f'/diarios/{did}/editar').get_data(as_text=True)
        assert f'<option value="{eid}" selected>Equipe preservada no diário (inativa)</option>' in html
        html=client.get('/diarios/novo').get_data(as_text=True)
        assert 'Equipe preservada no diário (inativa)' not in html
    finally:
        conn.close()
