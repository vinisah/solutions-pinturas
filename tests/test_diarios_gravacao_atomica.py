import sqlite3
import pytest
import database as db
from tests.forms import post_form
from services.diarios import salvar, FILHOS
from tests.test_diario import _obra, _func, _diario_completo


def falhar_materiais(conn):
    conn.execute("CREATE TEMP TRIGGER impedir_material BEFORE INSERT ON diario_materiais BEGIN SELECT RAISE(ABORT,'falha'); END")


def test_novo_diario_nao_fica_salvo_pela_metade(conn):
    oid=_obra(conn)
    falhar_materiais(conn)
    sequencia=[tuple(r) for r in conn.execute('SELECT * FROM diarios_sequencias ORDER BY ano')]
    with pytest.raises(sqlite3.IntegrityError):
        salvar(conn,{'obra_id':oid,'data':'2026-09-18'},
               ([{'descricao':'Serviço'}],[],[{'material':'Tinta'}],[]),'Conferente')
    assert not conn.execute('SELECT 1 FROM diarios WHERE obra_id=?',(oid,)).fetchone()
    assert [tuple(r) for r in conn.execute('SELECT * FROM diarios_sequencias ORDER BY ano')]==sequencia


def test_edicao_desfaz_cabecalho_e_substituicao_de_filhos(conn):
    oid=_obra(conn)
    did=_diario_completo(conn,oid,_func(conn))
    before=db._snapshot(conn,'diarios','id=?',(did,),children=[(t,'diario_id') for t in FILHOS])
    falhar_materiais(conn)
    with pytest.raises(sqlite3.IntegrityError):
        salvar(conn,{'obra_id':oid,'data':'2026-09-18','resumo':'Novo resumo'},
               ([{'descricao':'Novo serviço'}],[],[{'material':'Material novo'}],[]),id_=did)
    assert db._snapshot(conn,'diarios','id=?',(did,),children=[(t,'diario_id') for t in FILHOS])==before


def test_duplicacao_nao_deixa_novo_cabecalho_apos_falha(conn):
    oid=_obra(conn)
    did=_diario_completo(conn,oid,_func(conn))
    falhar_materiais(conn)
    with pytest.raises(sqlite3.IntegrityError):
        db.duplicar_diario(conn,did,'Conferente')
    assert conn.execute('SELECT COUNT(*) FROM diarios WHERE obra_id=?',(oid,)).fetchone()[0]==1


def test_erro_de_edicao_preserva_texto_sem_salvar_cabecalho(client,monkeypatch):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        did=_diario_completo(conn,oid,_func(conn))
        before=db.get_diario(conn,did)
        def recusar(*args,**kwargs):
            raise db.ValidationError('Item recusado na conferência')
        monkeypatch.setattr(db,'_replace_diario_filhos',recusar)
        response=post_form(client,f'/diarios/{did}/editar',data={'obra_id':str(oid),'data':'2026-09-18',
            'resumo':'Texto que deve permanecer','efe_fid':'','efe_nome':'Nome digitado',
            'efe_funcao':'Pintor','efe_hi':'','efe_hf':'',
            'serv_desc':'Serviço digitado','serv_local':'','serv_pct':'','serv_obs':''})
        html=response.get_data(as_text=True)
        assert response.status_code==200
        assert 'Texto que deve permanecer' in html and 'Item recusado na conferência' in html
        assert db.get_diario(conn,did)==before
    finally:
        conn.close()
