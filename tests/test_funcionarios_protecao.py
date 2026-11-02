import pytest
import database as db
from tests.forms import form_data, post_form


@pytest.mark.parametrize('dados',[
    {'nome':' '}, {'nome':'x'*201}, {'nome':'Pessoa','email':'invalido'},
    {'nome':'Pessoa','status':'Outro'}, {'nome':'Pessoa','data_admissao':'31/02/2026'},
    {'nome':'Pessoa','telefone':'x'*51}, {'nome':'Pessoa','observacoes':'x'*3001},
])
def test_invalido_nao_cria_cadastro(conn,dados):
    antes = conn.execute('SELECT COUNT(*) FROM funcionarios').fetchone()[0]
    with pytest.raises(db.ValidationError):
        db.insert_funcionario(conn,dados)
    assert conn.execute('SELECT COUNT(*) FROM funcionarios').fetchone()[0] == antes


def test_data_brasileira_e_edicao_parcial(conn):
    fid = db.insert_funcionario(conn,{'nome':'Pessoa','data_admissao':'18/09/2026','funcao':'Técnico de acabamento'})
    db.update_funcionario(conn,fid,{'telefone':'(11) 99999-9999'})
    pessoa = db.get_funcionario(conn,fid)
    assert pessoa['data_admissao'] == '2026-09-18'
    assert pessoa['funcao'] == 'Técnico de acabamento'
    assert pessoa['nome'] == 'Pessoa'


def test_reenvio_http_nao_duplica(client):
    url = '/funcionarios/novo'
    dados = form_data(client,url,{'nome':'Reenvio de funcionário','status':'Ativo'})
    for _ in range(2):
        assert client.post(url,data=dados).status_code == 302
    conn = db.get_conn()
    try:
        assert conn.execute('SELECT COUNT(*) FROM funcionarios WHERE nome=?',(dados['nome'],)).fetchone()[0] == 1
    finally:
        conn.close()


def test_edicao_antiga_preserva_campos_e_nao_sobrescreve(client):
    conn = db.get_conn()
    try:
        fid = db.insert_funcionario(conn,{'nome':'Nome inicial','funcao':'Função personalizada'})
        url = f'/funcionarios/editar/{fid}'
        antigo = form_data(client,url,{'nome':'Preenchimento antigo','funcao':'Função personalizada'})
        assert post_form(client,url,data={'nome':'Nome mais recente','funcao':'Função personalizada'}).status_code == 302
        resposta = client.post(url,data=antigo)
        html = resposta.get_data(as_text=True)
        assert 'alterado após' in html and 'Preenchimento antigo' in html
        assert 'value="Função personalizada"' in html
        assert db.get_funcionario(conn,fid)['nome'] == 'Nome mais recente'
        assert f'value="{antigo["versao"]}"' in html
    finally:
        conn.close()


def test_edicao_sem_versao_recusada(client,csrf_token):
    conn = db.get_conn()
    try:
        fid = db.insert_funcionario(conn,{'nome':'Pessoa preservada'})
        resposta = client.post(f'/funcionarios/editar/{fid}',data={'csrf_token':csrf_token,'nome':'Indevido'})
        assert resposta.status_code == 200
        assert db.get_funcionario(conn,fid)['nome'] == 'Pessoa preservada'
    finally:
        conn.close()
