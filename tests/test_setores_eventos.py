import sqlite3
import pytest
import database as db
from services.setores import consultar_eventos
from tests.test_diario import _obra


def test_ciclo_autoria_e_reenvio(conn):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Fachada','descricao':'Original'},chave='setor-evento',quem='Criador')
    assert db.insert_setor(conn,oid,{'nome':'Fachada','descricao':'Original'},chave='setor-evento',quem='Criador') == sid
    db.delete_setor(conn,sid,'Conferente',chave='exc-setor-evento')
    db.delete_setor(conn,sid,'Conferente',chave='exc-setor-evento')
    lix = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
    db.restaurar_lixeira(conn,lix['id'],quem='Restaurador')
    itens, mais = consultar_eventos(conn)
    itens = [i for i in itens if i['setor_id']==sid]
    assert [i['acao'] for i in itens] == ['Restauração da lixeira','Exclusão','Cadastro']
    assert [i['usuario'] for i in itens] == ['Restaurador','Conferente','Criador']
    assert all(i['dados']['descricao']=='Original' and i['obra_id']==oid for i in itens)


@pytest.mark.parametrize('acao', ['criar','excluir','restaurar'])
def test_evento_e_operacao_sao_atomicos(conn, acao):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Preservado'})
    if acao == 'restaurar':
        db.delete_setor(conn,sid)
        lix = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
    antes = db.get_setores_obra(conn,oid)
    conn.execute("CREATE TRIGGER falha_setor_evento BEFORE INSERT ON setor_eventos BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        if acao == 'criar':
            db.insert_setor(conn,oid,{'nome':'Novo'},chave='falha-setor-evento')
        elif acao == 'excluir':
            db.delete_setor(conn,sid,chave='falha-setor-evento')
        else:
            db.restaurar_lixeira(conn,lix['id'])
    assert db.get_setores_obra(conn,oid) == antes
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='falha-setor-evento'").fetchone()
    if acao == 'restaurar':
        assert any(r['id']==lix['id'] for r in db.get_lixeira(conn,tipo='setor'))


def test_historico_paginado_e_protegido(client,client_viewer,client_anon):
    conn = db.get_conn()
    try:
        oid = _obra(conn)
        for n in range(52):
            db.insert_setor(conn,oid,{'nome':f'<Setor {n}>'},quem='Conferente fictício')
        a,mais = consultar_eventos(conn)
        b,_ = consultar_eventos(conn,a[-1]['id'])
        assert len(a)==50 and mais
        assert len({i['id'] for i in a+b}) == len(a+b)
        assert len([i for i in a+b if i['obra_id']==oid]) == 52
    finally:
        conn.close()
    html = client.get('/setores/historico').get_data(as_text=True)
    assert '&lt;Setor 51&gt;' in html and 'Conferente fictício' in html
    assert client_viewer[0].get('/setores/historico').status_code == 200
    assert client_anon.get('/setores/historico').status_code == 302
    assert client.get('/setores/historico?antes=abc').status_code == 302



def test_exclusao_e_recuperacao_junto_com_obra(conn):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Setor da obra'})
    db.delete_obra(conn,oid,quem='Autor exclusão')
    lix = next(r for r in db.get_lixeira(conn,tipo='obra') if r['ref_id']==oid)
    db.restaurar_lixeira(conn,lix['id'],quem='Autor recuperação')
    itens,_ = consultar_eventos(conn)
    itens = [i for i in itens if i['setor_id']==sid]
    assert [i['acao'] for i in itens] == ['Restauração junto com a obra','Exclusão junto com a obra','Cadastro']
    assert itens[0]['usuario']=='Autor recuperação'
    assert itens[1]['usuario']=='Autor exclusão'
    assert db.get_setores_obra(conn,oid)[0]['id']==sid
