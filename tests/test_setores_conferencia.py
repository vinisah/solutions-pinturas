import database as db
from tests.test_diario import _obra
from tests.forms import form_data


def preparar(conn):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Setor conferido'})
    return oid,sid,f'/setores/{sid}/excluir'


def test_reenvio_nao_repete_exclusao_apos_restauracao(client):
    conn = db.get_conn()
    try:
        oid,sid,url = preparar(conn)
        dados = form_data(client,url)
        assert db.get_setores_obra(conn,oid)
        assert client.post(url,data=dados).status_code == 302
        item = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
        assert client.post(url,data=dados).status_code == 302
        assert len([r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid]) == 1
        db.restaurar_lixeira(conn,item['id'])
        assert client.post(url,data=dados).status_code == 302
        assert db.get_setores_obra(conn,oid)[0]['id'] == sid
    finally:
        conn.close()


def test_formulario_antigo_nao_exclui_setor_recuperado(client):
    conn = db.get_conn()
    try:
        oid,sid,url = preparar(conn)
        antigo = form_data(client,url)
        outro = form_data(client,url)
        assert client.post(url,data=outro).status_code == 302
        item = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
        db.restaurar_lixeira(conn,item['id'])
        resposta = client.post(url,data=antigo)
        assert resposta.status_code == 200
        assert 'alterado após' in resposta.get_data(as_text=True)
        assert db.get_setores_obra(conn,oid)[0]['id'] == sid
    finally:
        conn.close()


def test_sem_versao_ou_sem_assinatura_nao_exclui(client):
    conn = db.get_conn()
    try:
        oid,sid,url = preparar(conn)
        for campo in ('versao','operacao_token'):
            dados = form_data(client,url)
            dados.pop(campo)
            assert client.post(url,data=dados).status_code == 200
            assert db.get_setores_obra(conn,oid)[0]['id'] == sid
    finally:
        conn.close()
