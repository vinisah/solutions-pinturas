import sqlite3
import pytest
import database as db
from tests.test_equipes_transacionais import funcionario


def preparar(conn):
    f1, f2 = funcionario(conn), funcionario(conn)
    eid = db.insert_equipe(conn, {'nome':'Equipe recuperável','encarregado_id':f1}, [f1,f2])
    conn.execute('UPDATE equipe_membros SET ativo=0,funcao_equipe=? WHERE equipe_id=? AND funcionario_id=?', ('Pintor',eid,f2))
    conn.commit()
    before = db.get_equipe(conn,eid)
    membros = [dict(r) for r in conn.execute('SELECT * FROM equipe_membros WHERE equipe_id=? ORDER BY id',(eid,))]
    return eid, before, membros


def arquivo(conn,eid):
    return next(l for l in db.get_lixeira(conn,tipo='equipe') if l['ref_id']==eid)


def test_restaura_identidade_composicao_inativa_e_encarregado(conn):
    eid,before,membros = preparar(conn)
    db.delete_equipe(conn,eid,'Conferente')
    lix=arquivo(conn,eid)
    assert lix['excluido_por']=='Conferente'
    assert db.restaurar_lixeira(conn,lix['id'])==('equipe',eid)
    after=db.get_equipe(conn,eid)
    assert after['encarregado_id']==before['encarregado_id']
    assert [dict(r) for r in conn.execute('SELECT * FROM equipe_membros WHERE equipe_id=? ORDER BY id',(eid,))]==membros
    with pytest.raises(db.ValidationError,match='alterado'):
        db.update_equipe(conn,eid,{'nome':'Antiga'},[],versao=before['versao'])


def test_obra_arquivada_mantem_vinculo(conn):
    eid,_,_=preparar(conn)
    oid=db.insert_obra(conn,{'nome':'Obra da equipe','cliente':'Cliente','equipe_id':eid})
    db.delete_obra(conn,oid)
    with pytest.raises(db.ValidationError,match='lixeira'):
        db.delete_equipe(conn,eid)
    assert db.get_equipe(conn,eid)


def test_falha_exclusao_preserva_toda_composicao(conn):
    eid,before,membros=preparar(conn)
    conn.execute("CREATE TEMP TRIGGER impedir_equipe BEFORE DELETE ON equipes BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.delete_equipe(conn,eid)
    assert db.get_equipe(conn,eid)==before
    assert [dict(r) for r in conn.execute('SELECT * FROM equipe_membros WHERE equipe_id=? ORDER BY id',(eid,))]==membros
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='equipe' AND ref_id=?",(eid,)).fetchone()


def test_conflito_de_vinculo_recusa_sem_restaurar_parcialmente(conn):
    eid,_,membros=preparar(conn)
    db.delete_equipe(conn,eid)
    lix=arquivo(conn,eid)
    outro=db.insert_equipe(conn,{'nome':'Outra equipe'})
    conn.execute('INSERT INTO equipe_membros(id,equipe_id,funcionario_id) VALUES (?,?,?)',(membros[0]['id'],outro,membros[0]['funcionario_id']))
    conn.commit()
    with pytest.raises(db.ValidationError,match='vínculo'):
        db.restaurar_lixeira(conn,lix['id'])
    assert not db.get_equipe(conn,eid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?',(lix['id'],)).fetchone()


def test_funcionario_ausente_recusa_restauracao_sem_apagar_arquivo(conn):
    eid,before,_=preparar(conn)
    db.delete_equipe(conn,eid)
    lix=arquivo(conn,eid)
    conn.execute('DELETE FROM funcionarios WHERE id=?',(before['encarregado_id'],))
    conn.commit()
    with pytest.raises(db.ValidationError,match='funcionário'):
        db.restaurar_lixeira(conn,lix['id'])
    assert not db.get_equipe(conn,eid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?',(lix['id'],)).fetchone()


def test_leitor_sem_acoes_de_cadastro(client_user):
    client,_,_=client_user
    conn=db.get_conn()
    try:
        eid,_,_=preparar(conn)
        conn.execute("UPDATE usuarios SET perm_diario=0,perm_visualizacao=1 WHERE username='comum'")
        conn.commit()
        html=client.get('/equipes').get_data(as_text=True)
        assert 'Equipe recuperável' in html
        assert 'href="/equipes/nova"' not in html
        assert f'href="/equipes/editar/{eid}"' not in html
        assert client.get(f'/equipes/editar/{eid}').status_code==302
    finally:
        conn.close()
