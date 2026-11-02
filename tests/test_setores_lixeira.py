import sqlite3
import pytest
import database as db
from tests.test_diario import _obra


def arquivado(conn):
    oid = _obra(conn)
    sid = db.insert_setor(conn, oid, {'nome':'Fachada','descricao':'Descrição original','status':'Concluído'})
    antes = dict(conn.execute('SELECT * FROM obra_setores WHERE id=?',(sid,)).fetchone())
    db.delete_setor(conn, sid, 'Conferente')
    item = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
    return oid,sid,item,antes


def test_restaura_setor_com_identidade_e_dados_originais(conn):
    oid,sid,item,antes = arquivado(conn)
    assert not db.get_setores_obra(conn,oid)
    assert 'Fachada' in item['rotulo'] and 'Obra Teste' in item['rotulo']
    assert 'Conferente' in str(item)
    assert db.restaurar_lixeira(conn,item['id']) == ('setor',sid)
    assert dict(conn.execute('SELECT * FROM obra_setores WHERE id=?',(sid,)).fetchone()) == {**antes,'versao':antes['versao']+1}
    assert not any(r['id']==item['id'] for r in db.get_lixeira(conn))


def test_nome_igual_bloqueia_restauracao_sem_substituir(conn):
    oid,sid,item,antes = arquivado(conn)
    novo = db.insert_setor(conn,oid,{'nome':' FACHADA '})
    with pytest.raises(db.ValidationError,match='mesmo nome|esse nome'):
        db.restaurar_lixeira(conn,item['id'])
    assert [s['id'] for s in db.get_setores_obra(conn,oid)] == [novo]
    assert any(r['id']==item['id'] for r in db.get_lixeira(conn))


def test_identificacao_ocupada_nao_e_substituida(conn):
    oid,sid,item,antes = arquivado(conn)
    conn.execute('INSERT INTO obra_setores(id,obra_id,nome) VALUES (?,?,?)',(sid,oid,'Outro setor'))
    conn.commit()
    with pytest.raises(db.ValidationError,match='identificação original'):
        db.restaurar_lixeira(conn,item['id'])
    assert db.get_setores_obra(conn,oid)[0]['nome'] == 'Outro setor'


def test_obra_precisa_ser_restaurada_primeiro(conn):
    oid,sid,item,antes = arquivado(conn)
    db.delete_obra(conn,oid)
    with pytest.raises(db.ValidationError,match='primeiro a obra'):
        db.restaurar_lixeira(conn,item['id'])
    obra = next(r for r in db.get_lixeira(conn,tipo='obra') if r['ref_id']==oid)
    db.restaurar_lixeira(conn,obra['id'])
    db.restaurar_lixeira(conn,item['id'])
    assert db.get_setores_obra(conn,oid)[0]['id'] == sid


def test_falha_na_exclusao_nao_deixa_arquivo_duplicado(conn):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Setor protegido'})
    conn.execute("CREATE TRIGGER falha_setor BEFORE DELETE ON obra_setores BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError,match='falha simulada'):
        db.delete_setor(conn,sid)
    assert db.get_setores_obra(conn,oid)[0]['id'] == sid
    assert not any(r['ref_id']==sid for r in db.get_lixeira(conn,tipo='setor'))


def test_exclusao_e_recuperacao_pela_interface(client, csrf_token):
    conn = db.get_conn()
    try:
        oid = _obra(conn)
        sid = db.insert_setor(conn,oid,{'nome':'Setor recuperável'})
        from tests.forms import form_data
        url = f'/setores/{sid}/excluir'
        dados = form_data(client,url,{'obra_id':'999999'})
        resposta = client.post(url,data=dados)
        assert resposta.status_code == 302
        assert resposta.location.endswith(f'/obras/{oid}/setores')
        item = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==sid)
        assert 'Setor recuperável' in client.get('/admin/lixeira').get_data(as_text=True)
        resposta = client.post(f"/admin/lixeira/{item['id']}/restaurar",data={'csrf_token':csrf_token})
        assert resposta.status_code == 302
        assert db.get_setores_obra(conn,oid)[0]['id'] == sid
    finally:
        conn.close()
