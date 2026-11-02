import pytest
import database as db
from tests.forms import form_data
from tests.test_diario import _obra


def test_setor_em_diario_arquivado_preserva_restauracao(conn):
    oid=_obra(conn)
    sid=db.insert_setor(conn,oid,{'nome':'Fachada'})
    did=db.create_diario(conn,{'obra_id':oid,'setor_id':sid,'data':'2026-09-18'},'Conferente')
    db.delete_diario(conn,did)
    with pytest.raises(db.ValidationError,match='lixeira'):
        db.delete_setor(conn,sid)
    lix=next(l for l in db.get_lixeira(conn,tipo='diario') if l['ref_id']==did)
    db.restaurar_lixeira(conn,lix['id'])
    assert db.get_diario(conn,did)['setor_id']==sid


@pytest.mark.parametrize('dados',[{'nome':' '},{'nome':'x'*201},{'nome':'Fachada','status':'qualquer'},
                                 {'nome':'Fachada','descricao':'x'*2001}])
def test_setor_invalido_nao_e_gravado(conn,dados):
    oid=_obra(conn)
    with pytest.raises(db.ValidationError):
        db.insert_setor(conn,oid,dados)
    assert not db.get_setores_obra(conn,oid)


def test_duplicidade_so_na_mesma_obra(conn):
    oid,outra=_obra(conn,'A'),_obra(conn,'B')
    sid=db.insert_setor(conn,oid,{'nome':'Fachada'},chave='setor')
    assert db.insert_setor(conn,oid,{'nome':'Fachada'},chave='setor')==sid
    with pytest.raises(db.ValidationError,match='Já existe'):
        db.insert_setor(conn,oid,{'nome':' FACHADA '})
    assert db.insert_setor(conn,outra,{'nome':'Fachada'})!=sid


def test_formulario_preserva_erro_e_reenvio(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        url=f'/obras/{oid}/setores'
        dados=form_data(client,url,{'nome':'Setor HTTP','descricao':'Descrição mantida','status':'Liberado'})
        for _ in range(2):
            assert client.post(url,data=dados).status_code==302
        assert len(db.get_setores_obra(conn,oid))==1
        dados=form_data(client,url,{'nome':'Setor HTTP','descricao':'Descrição mantida','status':'Concluído'})
        html=client.post(url,data=dados).get_data(as_text=True)
        assert 'Já existe' in html and 'Descrição mantida' in html
        assert '<option selected>Concluído</option>' in html
    finally:
        conn.close()


@pytest.mark.parametrize('conteudo', ['{quebrado', 'null', '[]', '{}', '{"pai":[]}'])
def test_diario_ilegivel_nao_autoriza_exclusao_de_setor(conn, conteudo):
    oid = _obra(conn)
    sid = db.insert_setor(conn,oid,{'nome':'Setor preservado'})
    did = db.create_diario(conn,{'obra_id':oid,'setor_id':sid,'data':'2026-09-18'},'Conferente')
    db.delete_diario(conn,did)
    conn.execute("UPDATE lixeira SET snapshot_json=? WHERE tipo='diario' AND ref_id=?",(conteudo,did))
    conn.commit()
    with pytest.raises(db.ValidationError,match='diário inválido'):
        db.delete_setor(conn,sid,chave='excluir-incerto')
    assert any(s['id']==sid for s in db.get_setores_obra(conn,oid))
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='excluir-incerto'").fetchone()
    assert not any(r['ref_id']==sid for r in db.get_lixeira(conn,tipo='setor'))
