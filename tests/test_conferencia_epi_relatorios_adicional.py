import pytest
import database as db
from services.apresentacao_epi import preparar_entrega
from services.relatorios import preparar_movimento
from tests.test_epi_conferencia import entrega

@pytest.mark.parametrize('snapshot',[None,'',' '])
def test_unidade_historica_ausente(client,entrega,snapshot):
    fid,eid=entrega
    conn=db.get_conn()
    try:
        conn.execute('UPDATE estoque_movimentos SET unidade_snapshot=? WHERE estoque_id=?',(snapshot,eid))
        conn.commit()
        assert db.get_epi_entregas(conn,fid)[0]['unidade']=='Não registrada'
    finally: conn.close()
    assert 'Não registrada' in client.get(f'/epi/ficha/{fid}').get_data(as_text=True)

def test_entrega_sem_cadastro_preserva_unidade(client,entrega):
    fid,eid=entrega
    conn=db.get_conn()
    try:
        conn.execute('UPDATE estoque_movimentos SET estoque_id=NULL WHERE estoque_id=?',(eid,))
        conn.commit()
        registro=db.get_epi_entregas(conn,fid)[0]
        assert registro['unidade']=='UN'
    finally: conn.close()
    assert '1,50 UN' in client.get(f'/epi/ficha/{fid}').get_data(as_text=True)

def test_data_com_offset_preservada_em_brasilia():
    registro=preparar_entrega({'timestamp':'2026-09-19T01:00:00Z','quantidade':'1,5','unidade_snapshot':'UN'})
    assert registro['data_texto']=='18/09/2026'
    assert registro['data_hora_texto']=='18/09/2026 22:00'

@pytest.mark.parametrize('tipo,qtd,esperado,unidade',[
    ('Saldo inicial',1.5,'+1,50',True),('Saldo inicial',0,'+0,00',True),
    ('Saldo inicial',-1,'A conferir',False),('Cadastro',0,'Sem alteração de saldo',False),
    ('Cadastro',2,'A conferir',False),('Cadastro',None,'A conferir',False)])
def test_significado_de_saldo_inicial_e_cadastro(tipo,qtd,esperado,unidade):
    original={'tipo':tipo,'quantidade':qtd}
    resultado=preparar_movimento(original)
    assert resultado['quantidade_texto']==esperado
    assert resultado['mostrar_unidade']==unidade
    assert 'quantidade_texto' not in original

def test_relatorios_admin_conserva_historico(client):
    conn=db.get_conn()
    try:
        eid=db.insert_estoque(conn,{'produto':'Auditoria admin relatórios','quantidade':2,'preco_unit':'123,45'})
        db.update_estoque(conn,eid,{'preco_unit':'678,91'},usuario='Conferente')
    finally: conn.close()
    html=client.get('/relatorios').get_data(as_text=True)
    assert '123.45' in html and '678.91' in html
    assert 'Sem alteração de saldo' in html and '+2,00 UN' in html
