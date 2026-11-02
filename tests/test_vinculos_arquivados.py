import json
import pytest
import database as db
from services.vinculos_arquivados import possui_vinculo
from tests.test_diario import _obra


@pytest.mark.parametrize('area,tipo', [('obra','diario'),('cliente','obra'),('equipe','obra'),('equipe','diario')])
@pytest.mark.parametrize('conteudo', ['{ilegível','null','[]','{}','{"pai":[]}'])
def test_arquivo_invalido_impede_exclusao_sem_alterar_cadastro(conn,area,tipo,conteudo):
    if area == 'obra':
        id_ = _obra(conn)
        excluir, consultar = db.delete_obra, db.get_obra
    elif area == 'cliente':
        id_ = db.insert_cliente(conn,{'nome':'Cliente preservado'})
        excluir, consultar = db.delete_cliente, db.get_cliente
    else:
        id_ = db.insert_equipe(conn,{'nome':'Equipe preservada'},[])
        excluir, consultar = db.delete_equipe, db.get_equipe
    antes = consultar(conn,id_)
    db.arquivar(conn,tipo,999999,'Arquivo fictício',{'pai':{}},'Teste')
    conn.execute('UPDATE lixeira SET snapshot_json=? WHERE tipo=? AND ref_id=999999',(conteudo,tipo))
    conn.commit()
    with pytest.raises(db.ValidationError,match='inválido na lixeira'):
        excluir(conn,id_)
    assert consultar(conn,id_) == antes
    assert not conn.execute('SELECT 1 FROM lixeira WHERE tipo=? AND ref_id=?',(area,id_)).fetchone()


@pytest.mark.parametrize('referencia', [True,'123','ilegível',-1,0,[],{}])
def test_referencia_ilegivel_nao_e_tratada_como_ausente(conn,referencia):
    db.arquivar(conn,'obra',999999,'Arquivo fictício',{'pai':{'cliente_id':referencia}},'Teste')
    conn.commit()
    with pytest.raises(db.ValidationError):
        possui_vinculo(conn,('obra',),'cliente_id',123)


def test_referencias_validas_e_opcional_ausente(conn):
    db.arquivar(conn,'obra',999999,'Arquivo fictício',{'pai':{'cliente_id':123}},'Teste')
    conn.commit()
    assert possui_vinculo(conn,('obra',),'cliente_id',123)
    assert not possui_vinculo(conn,('obra',),'cliente_id',124)
    assert not possui_vinculo(conn,('obra',),'equipe_id',123)
