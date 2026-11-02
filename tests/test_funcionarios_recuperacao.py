import sqlite3
import pytest
import database as db
from services.funcionarios import recuperar_desligado
from tests.forms import form_data


def desligar(conn):
    fid = db.insert_funcionario(conn,{'nome':'Pessoa com entrega','funcao':'Pintor'})
    iid = db.insert_estoque(conn,{'produto':'Protetor recuperacao','tipo_item':'EPI','ca':'CA-55','quantidade':4})
    assert db.registrar_saida_estoque(conn,iid,1,'EPI','','Conferente',funcionario_id=fid)[0]
    db.delete_funcionario(conn,fid)
    return fid


def test_recuperacao_preserva_ficha_identidade_e_exige_ativacao(conn):
    fid = desligar(conn)
    antes = db.get_epi_entregas(conn,fid)
    retido = db.get_funcionario_retido(conn,fid)
    assert recuperar_desligado(conn,fid,'Exclusão acidental','Admin',versao=retido['versao'],chave='recuperar') == fid
    atual = db.get_funcionario(conn,fid)
    assert atual['status'] == 'Inativo' and atual['excluido_em'] is None
    assert atual['versao'] > retido['versao']
    assert db.get_epi_entregas(conn,fid) == antes
    evento = conn.execute('SELECT * FROM funcionario_recuperacoes WHERE funcionario_id=?',(fid,)).fetchone()
    assert evento['usuario']=='Admin' and evento['motivo']=='Exclusão acidental'
    assert evento['excluido_em_anterior'] == retido['excluido_em']
    recuperar_desligado(conn,fid,'Exclusão acidental','Admin',versao=retido['versao'],chave='recuperar')
    assert conn.execute('SELECT COUNT(*) FROM funcionario_recuperacoes WHERE funcionario_id=?',(fid,)).fetchone()[0] == 1


def test_falha_no_registro_desfaz_recuperacao(conn):
    fid = desligar(conn)
    antes = db.get_funcionario_retido(conn,fid)
    conn.execute("CREATE TRIGGER falha_recuperacao BEFORE INSERT ON funcionario_recuperacoes BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        recuperar_desligado(conn,fid,'Conferência','Admin',chave='falha')
    assert db.get_funcionario_retido(conn,fid) == antes
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='falha'").fetchone()


def test_prazo_encerrado_nao_e_recuperado(conn):
    fid = desligar(conn)
    conn.execute("UPDATE funcionarios SET reter_ate='2000-01-01' WHERE id=?",(fid,))
    conn.commit()
    with pytest.raises(db.ValidationError,match='não disponível'):
        recuperar_desligado(conn,fid,'Conferência')
    assert not db.get_funcionario(conn,fid)


def test_http_lista_conferencia_motivo_e_reenvio(client):
    conn = db.get_conn()
    try:
        fid = desligar(conn)
        assert 'Pessoa com entrega' in client.get('/funcionarios/desligados').get_data(as_text=True)
        url = f'/funcionarios/{fid}/recuperar'
        dados = form_data(client,url,{'motivo':''})
        html = client.post(url,data=dados).get_data(as_text=True)
        assert 'Informe o motivo' in html
        assert not db.get_funcionario(conn,fid)
        dados = form_data(client,url,{'motivo':'Conferência do administrador'})
        for _ in range(2):
            assert client.post(url,data=dados).status_code == 302
        assert db.get_funcionario(conn,fid)['status']=='Inativo'
    finally:
        conn.close()


def test_versao_antiga_nao_recupera(conn):
    fid = desligar(conn)
    antiga = db.get_funcionario_retido(conn,fid)['versao']
    conn.execute("UPDATE funcionarios SET observacoes='Revisado' WHERE id=?",(fid,))
    conn.commit()
    with pytest.raises(db.ValidationError,match='alterado'):
        recuperar_desligado(conn,fid,'Conferência',versao=antiga)
    assert not db.get_funcionario(conn,fid)


def test_usuario_comum_nao_lista_nem_recupera(client_user):
    client,csrf,_ = client_user
    conn = db.get_conn()
    try:
        fid = desligar(conn)
        for url in ('/funcionarios/desligados',f'/funcionarios/{fid}/recuperar'):
            resposta = client.get(url)
            assert resposta.status_code == 302 and resposta.location.endswith('/')
        resposta = client.post(f'/funcionarios/{fid}/recuperar',data={'csrf_token':csrf,'motivo':'Não autorizado'})
        assert resposta.status_code == 302 and resposta.location.endswith('/')
        assert not db.get_funcionario(conn,fid)
    finally:
        conn.close()


def test_lista_paginada_e_filtro_invalido(client):
    conn = db.get_conn()
    try:
        conn.executemany("INSERT INTO funcionarios(nome,status,excluido_em,reter_ate) VALUES (?,'Desligado','2026-09-18','2099-01-01')",
                         [(f'Pessoa paginada {n:02d}',) for n in range(51)])
        conn.commit()
        html = client.get('/funcionarios/desligados').get_data(as_text=True)
        assert 'Próxima página' in html
        assert 'Pessoa paginada 50' in html and 'Pessoa paginada 00' not in html
        ultimo = conn.execute("SELECT id FROM funcionarios WHERE nome='Pessoa paginada 01'").fetchone()[0]
        html = client.get(f'/funcionarios/desligados?antes={ultimo}').get_data(as_text=True)
        assert 'Pessoa paginada 00' in html and 'Pessoa paginada 50' not in html
        assert client.get('/funcionarios/desligados?antes=invalido').status_code == 302
    finally:
        conn.close()
