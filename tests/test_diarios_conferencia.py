import database as db
from tests.forms import form_data
from tests.test_diario import _obra,_func,_diario_completo


def preparar():
    conn=db.get_conn()
    did=_diario_completo(conn,_obra(conn),_func(conn))
    return conn,did


def test_envio_exige_formulario_e_nao_repete_evento(client):
    conn,did=preparar()
    try:
        url=f'/diarios/{did}/enviar'
        dados=form_data(client,url)
        assert db.get_diario(conn,did)['status']=='Rascunho'
        incompleto={k:v for k,v in dados.items() if k!='operacao_token'}
        assert 'Reabra o formulário' in client.post(url,data=incompleto).get_data(as_text=True)
        for _ in range(2):
            assert client.post(url,data=dados).status_code==302
        assert db.get_diario(conn,did)['status']=='Enviado'
        assert conn.execute('SELECT COUNT(*) FROM diario_eventos WHERE diario_id=?',(did,)).fetchone()[0]==1
    finally:
        conn.close()


def test_aprovacao_antiga_preserva_observacao_sem_aprovar_novo_envio(client):
    conn,did=preparar()
    try:
        db.enviar_diario(conn,did)
        url=f'/diarios/{did}/aprovar'
        dados=form_data(client,url,{'obs':'Observação que deve permanecer'})
        db.pedir_correcao_diario(conn,did,'Revisor','Conferir texto')
        db.enviar_diario(conn,did)
        html=client.post(url,data=dados).get_data(as_text=True)
        assert 'alterado' in html and 'Observação que deve permanecer' in html
        assert f'name="versao" value="{dados["versao"]}"' in html
        assert db.get_diario(conn,did)['status']=='Enviado'
    finally:
        conn.close()


def test_correcao_com_motivo_e_limite_de_permissao(client,client_user):
    conn,did=preparar()
    try:
        db.enviar_diario(conn,did)
        url=f'/diarios/{did}/correcao'
        dados=form_data(client,url,{'obs':''})
        assert 'Informe o motivo' in client.post(url,data=dados).get_data(as_text=True)
        dados['obs']='Corrigir a descrição do serviço'
        assert client.post(url,data=dados).status_code==302
        assert db.get_diario(conn,did)['status']=='Correção'
        comum,_,_=client_user
        assert comum.get(url).status_code==302
        assert comum.get(f'/diarios/{did}/aprovar').status_code==302
    finally:
        conn.close()
