import sqlite3
import pytest
import database as db
from tests.test_diario import _obra


def criar(conn):
    return db.insert_funcionario(conn,{'nome':'Pessoa recuperável','funcao':'Pintor'})


def test_recuperacao_preserva_identidade_e_invalida_edicao_antiga(conn):
    fid = criar(conn)
    antes = db.get_funcionario(conn,fid)
    db.delete_funcionario(conn,fid,'Conferente')
    item = next(r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid)
    assert db.restaurar_lixeira(conn,item['id']) == ('funcionario',fid)
    assert db.get_funcionario(conn,fid) == {**antes,'versao':antes['versao']+1}
    with pytest.raises(db.ValidationError,match='alterado'):
        db.update_funcionario(conn,fid,{'nome':'Antigo'},versao=antes['versao'])


def test_conflito_de_identidade_nao_substitui_pessoa(conn):
    fid = criar(conn)
    db.delete_funcionario(conn,fid)
    item = next(r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid)
    conn.execute('INSERT INTO funcionarios(id,nome) VALUES (?,?)',(fid,'Outra pessoa'))
    conn.commit()
    with pytest.raises(db.ValidationError,match='identificação original'):
        db.restaurar_lixeira(conn,item['id'])
    assert db.get_funcionario(conn,fid)['nome'] == 'Outra pessoa'
    assert any(r['id']==item['id'] for r in db.get_lixeira(conn))


def test_falha_na_exclusao_desfaz_arquivo(conn):
    fid = criar(conn)
    conn.execute("CREATE TRIGGER falha_func BEFORE DELETE ON funcionarios BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError,match='falha simulada'):
        db.delete_funcionario(conn,fid)
    assert db.get_funcionario(conn,fid)
    assert not any(r['ref_id']==fid for r in db.get_lixeira(conn,tipo='funcionario'))


@pytest.mark.parametrize('status',['Ativa','Concluída'])
def test_movimentacao_preserva_responsavel(conn,status):
    fid = criar(conn)
    conn.execute("INSERT INTO movimentacoes(responsavel_id,responsavel_nome,status,origem,destino,data) VALUES (?,?,?,'Depósito','Obra','2026-09-18')",
                 (fid,'Pessoa recuperável',status))
    conn.commit()
    with pytest.raises(db.ValidationError,match='movimentações'):
        db.delete_funcionario(conn,fid)
    assert db.get_funcionario(conn,fid)


def test_diario_na_lixeira_preserva_pessoa(conn):
    fid = criar(conn)
    did = db.create_diario(conn,{'obra_id':_obra(conn),'data':'2026-09-18'},'Conferente')
    db.replace_diario_filhos(conn,did,[],[{'funcionario_id':fid,'nome':'Pessoa recuperável'}],[],[])
    db.delete_diario(conn,did)
    with pytest.raises(db.ValidationError,match='lixeira'):
        db.delete_funcionario(conn,fid)
    assert db.get_funcionario(conn,fid)


def test_ferramenta_nao_perde_responsavel(conn):
    fid = criar(conn)
    conn.execute("INSERT INTO ferramentas(tipo,numero_tipo,status,responsavel_id,responsavel_nome) VALUES ('Teste',1,'Em Uso',?,'Pessoa recuperável')",(fid,))
    conn.commit()
    with pytest.raises(db.ValidationError,match='ferramentas'):
        db.delete_funcionario(conn,fid)
    assert conn.execute("SELECT responsavel_id FROM ferramentas WHERE tipo='Teste'").fetchone()[0] == fid
