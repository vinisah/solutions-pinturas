import pytest
import database as db
from tests.forms import form_data
from tests.test_diarios_lixeira import preparar, arquivo


def test_confirmacao_reenvio_apos_restauracao_preserva_diario(client):
    conn = db.get_conn()
    try:
        did,antes = preparar(conn)
        url = f'/diarios/{did}/excluir'
        dados = form_data(client,url)
        assert db.get_diario(conn,did)
        assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='diario' AND ref_id=?",(did,)).fetchone()
        assert client.post(url,data=dados).status_code == 302
        assert not db.get_diario(conn,did)
        lix = arquivo(conn,did)
        db.restaurar_lixeira(conn,lix['id'])
        restaurado = db.get_diario(conn,did)
        assert client.post(url,data=dados).status_code == 302
        assert db.get_diario(conn,did) == restaurado
        assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='diario' AND ref_id=?",(did,)).fetchone()
    finally:
        conn.close()


def test_edicao_posterior_impede_exclusao(client):
    conn = db.get_conn()
    try:
        did,_ = preparar(conn)
        url = f'/diarios/{did}/excluir'
        dados = form_data(client,url)
        conn.execute('UPDATE diarios SET resumo=? WHERE id=?',('Novo preenchimento',did))
        conn.commit()
        html = client.post(url,data=dados).get_data(as_text=True)
        assert 'alterado após a abertura' in html
        assert db.get_diario(conn,did)['resumo']=='Novo preenchimento'
    finally:
        conn.close()


@pytest.mark.parametrize('campo',['versao','operacao_token'])
def test_protecao_exigida(client,campo):
    conn = db.get_conn()
    try:
        did,_ = preparar(conn)
        url = f'/diarios/{did}/excluir'
        dados = form_data(client,url)
        dados.pop(campo)
        client.post(url,data=dados)
        assert db.get_diario(conn,did)
    finally:
        conn.close()


def test_aprovado_e_usuario_comum_nao_podem_excluir(client_user):
    client,csrf,_ = client_user
    conn = db.get_conn()
    try:
        did,_ = preparar(conn)
        url = f'/diarios/{did}/excluir'
        assert client.get(url).status_code==302
        assert client.post(url,data={'csrf_token':csrf}).status_code==302
        conn.execute("UPDATE diarios SET status='Aprovado' WHERE id=?",(did,))
        conn.commit()
        with pytest.raises(db.ValidationError,match='aprovado'):
            db.delete_diario(conn,did,versao=db.get_diario(conn,did)['versao'],chave='aprovado')
        assert db.get_diario(conn,did)
    finally:
        conn.close()
