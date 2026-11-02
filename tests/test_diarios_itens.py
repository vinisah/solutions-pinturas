import pytest
import database as db
from tests.test_diario import _obra, _func, _diario_completo


@pytest.mark.parametrize('grupo,linha', [
    (0,{'descricao':'','local':'Bloco A'}), (0,{'descricao':'','percentual':0}),
    (1,{'nome':'','funcao':'Pintor'}), (1,{'nome':'Pessoa','hora_inicio':'25:00'}),
    (1,{'nome':'Pessoa','funcionario_id':'9223372036854775808'}),
    (2,{'material':'','quantidade':'5'}), (2,{'material':'Tinta','unidade':'x'*51}),
    (3,{'descricao':'','responsavel':'Conferente'}),
    (3,{'descricao':'Pintar','prazo':'31/02/2026'}),
    (3,{'descricao':'Pintar','status':'Qualquer'}),
])
def test_item_invalido_nao_apaga_conteudo(conn,grupo,linha):
    did=_diario_completo(conn,_obra(conn),_func(conn))
    before=db.get_diario(conn,did)
    listas=[[],[],[],[]]
    listas[grupo]=[linha]
    with pytest.raises(db.ValidationError):
        db.replace_diario_filhos(conn,did,*listas)
    assert db.get_diario(conn,did)==before


def test_linhas_vazias_e_prazo_brasileiro(conn):
    did=db.create_diario(conn,{'obra_id':_obra(conn),'data':'2026-09-18'},'Conferente')
    db.replace_diario_filhos(conn,did,[{'descricao':' '}],[{'nome':'','funcionario_id':None}],
        [{'material':''}],[{'descricao':'','tipo':'Outro','status':'Aberta'},
                         {'descricao':'Conferir pintura','prazo':'20/09/2026'}])
    diario=db.get_diario(conn,did)
    assert not diario['servicos'] and not diario['efetivo'] and not diario['materiais']
    assert len(diario['pendencias'])==1
    assert diario['pendencias'][0]['prazo']=='2026-09-20'
