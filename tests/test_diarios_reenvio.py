import database as db
from tests.forms import form_data
from tests.test_diario import _obra


def test_cadastro_reenviado_nao_repete_diario_nem_numero(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        dados=form_data(client,'/diarios/novo',{'obra_id':str(oid),'data':'2026-09-18'})
        primeira=client.post('/diarios/novo',data=dados)
        segunda=client.post('/diarios/novo',data=dados)
        assert primeira.status_code==segunda.status_code==302
        assert primeira.location==segunda.location
        assert conn.execute('SELECT COUNT(*) FROM diarios WHERE obra_id=?',(oid,)).fetchone()[0]==1
        dados.pop('operacao_token')
        assert 'Reabra o formulário' in client.post('/diarios/novo',data=dados).get_data(as_text=True)
    finally:
        conn.close()


def test_edicao_reenviada_retorna_resultado_sem_regravar(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        did=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
        url=f'/diarios/{did}/editar'
        dados=form_data(client,url,{'obra_id':str(oid),'data':'2026-09-18','resumo':'Resumo novo'})
        assert client.post(url,data=dados).status_code==302
        before=db.get_diario(conn,did)
        assert client.post(url,data=dados).status_code==302
        assert db.get_diario(conn,did)==before
        dados['resumo']='Outro resumo com mesma chave'
        html=client.post(url,data=dados).get_data(as_text=True)
        assert 'já foi enviado com outros dados' in html
        assert db.get_diario(conn,did)==before
    finally:
        conn.close()


def test_foto_alterada_impede_edicao_antiga(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        did=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
        url=f'/diarios/{did}/editar'
        dados=form_data(client,url,{'obra_id':str(oid),'data':'2026-09-18','resumo':'Preenchimento antigo'})
        db.add_diario_foto(conn,did,'teste.jpg','Outros','Legenda','Conferente')
        response=client.post(url,data=dados)
        html=response.get_data(as_text=True)
        assert response.status_code==200 and 'alterado' in html and 'Preenchimento antigo' in html
        assert f'name="versao" value="{dados["versao"]}"' in html
        assert db.get_diario(conn,did)['resumo']!='Preenchimento antigo'
    finally:
        conn.close()
