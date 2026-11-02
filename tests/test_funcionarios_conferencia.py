import database as db
from tests.forms import form_data


def preparar(conn):
    fid = db.insert_funcionario(conn,{'nome':'Pessoa conferida','funcao':'Pintor'})
    return fid,f'/funcionarios/excluir/{fid}'


def test_get_nao_exclui_e_reenvio_nao_remove_restaurado(client):
    conn = db.get_conn()
    try:
        fid,url = preparar(conn)
        dados = form_data(client,url)
        assert db.get_funcionario(conn,fid)
        assert client.post(url,data=dados).status_code == 302
        item = next(r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid)
        assert client.post(url,data=dados).status_code == 302
        assert len([r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid]) == 1
        db.restaurar_lixeira(conn,item['id'])
        assert client.post(url,data=dados).status_code == 302
        assert db.get_funcionario(conn,fid)
    finally:
        conn.close()


def test_formulario_antigo_nao_exclui_apos_edicao(client):
    conn = db.get_conn()
    try:
        fid,url = preparar(conn)
        dados = form_data(client,url)
        db.update_funcionario(conn,fid,{'nome':'Nome atualizado'})
        resposta = client.post(url,data=dados)
        assert resposta.status_code == 200
        assert 'alterado após' in resposta.get_data(as_text=True)
        assert db.get_funcionario(conn,fid)['nome'] == 'Nome atualizado'
    finally:
        conn.close()


def test_formulario_sem_assinatura_ou_versao_nao_exclui(client):
    conn = db.get_conn()
    try:
        fid,url = preparar(conn)
        for campo in ('operacao_token','versao'):
            dados = form_data(client,url)
            dados.pop(campo)
            assert client.post(url,data=dados).status_code == 200
            assert db.get_funcionario(conn,fid)
    finally:
        conn.close()


def test_desligamento_com_entrega_pessoal_nao_repete(client):
    conn = db.get_conn()
    try:
        fid,url = preparar(conn)
        iid = db.insert_estoque(conn,{'produto':'Protetor de teste','tipo_item':'EPI','ca':'CA-55','quantidade':4})
        assert db.registrar_saida_estoque(conn,iid,1,'EPI','','Conferente',funcionario_id=fid)[0]
        dados = form_data(client,url)
        assert client.post(url,data=dados).status_code == 302
        antes = db.get_funcionario_retido(conn,fid)
        assert antes['excluido_em']
        assert client.post(url,data=dados).status_code == 302
        assert db.get_funcionario_retido(conn,fid) == antes
        assert db.get_epi_entregas(conn,fid)
    finally:
        conn.close()
