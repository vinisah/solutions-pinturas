import sqlite3
import pytest
import database as db


def funcionario(conn, status='Ativo'):
    fid = conn.execute('INSERT INTO funcionarios(nome,status) VALUES (?,?)', ('Integrante teste',status)).lastrowid
    conn.commit()
    return fid


@pytest.mark.parametrize('membros', [['abc'], [9223372036854775808], [999999999]])
def test_integrante_invalido_nao_cria_equipe(conn, membros):
    with pytest.raises(db.ValidationError):
        db.insert_equipe(conn, {'nome':'Equipe inválida'}, membros)
    assert not conn.execute("SELECT 1 FROM equipes WHERE nome='Equipe inválida'").fetchone()


def test_repeticao_e_novo_vinculo_inativo_recusados(conn):
    fid = funcionario(conn)
    with pytest.raises(db.ValidationError, match='repetidos'):
        db.insert_equipe(conn, {'nome':'Duplicada'}, [fid,fid])
    inativo = funcionario(conn, 'Inativo')
    for dados, membros in [({'nome':'Nova'},[inativo]), ({'nome':'Nova','encarregado_id':inativo},[])]:
        with pytest.raises(db.ValidationError, match='ativos'):
            db.insert_equipe(conn, dados, membros)


def test_vinculo_inativo_existente_preservado_e_versao_protegida(conn):
    fid = funcionario(conn)
    eid = db.insert_equipe(conn, {'nome':'Equipe original','encarregado_id':fid}, [fid])
    before = db.get_equipe(conn, eid)
    conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (fid,))
    conn.commit()
    db.update_equipe(conn, eid, {'nome':'Nome novo'}, [fid], versao=before['versao'])
    after = db.get_equipe(conn, eid)
    assert after['encarregado_id'] == fid and len(after['membros']) == 1
    with pytest.raises(db.ValidationError, match='alterado'):
        db.update_equipe(conn, eid, {'nome':'Formulário antigo'}, [], versao=before['versao'])
    assert db.get_equipe(conn, eid) == after


def test_falha_em_integrante_desfaz_cadastro_e_reenvio(conn):
    fid = funcionario(conn)
    conn.execute("CREATE TEMP TRIGGER impedir_membro BEFORE INSERT ON equipe_membros BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.insert_equipe(conn, {'nome':'Equipe parcial'}, [fid], chave='equipe-falha')
    assert not conn.execute("SELECT 1 FROM equipes WHERE nome='Equipe parcial'").fetchone()
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='equipe-falha'").fetchone()


def test_reenvio_nao_repete_e_alteracao_de_membro_invalida_versao(conn):
    fid = funcionario(conn)
    eid = db.insert_equipe(conn, {'nome':'Equipe única'}, [fid], chave='equipe-unica')
    assert db.insert_equipe(conn, {'nome':'Equipe única'}, [fid], chave='equipe-unica') == eid
    before = db.get_equipe(conn, eid)
    assert len(before['membros']) == 1
    conn.execute('UPDATE equipe_membros SET ativo=0 WHERE equipe_id=?', (eid,))
    conn.commit()
    with pytest.raises(db.ValidationError, match='alterado'):
        db.update_equipe(conn, eid, {'nome':'Antigo'}, [fid], versao=before['versao'])


def test_falha_na_edicao_preserva_nome_composicao_e_versao(conn):
    fid, novo = funcionario(conn), funcionario(conn)
    eid = db.insert_equipe(conn, {'nome':'Equipe estável'}, [fid])
    before = db.get_equipe(conn, eid)
    conn.execute("CREATE TEMP TRIGGER impedir_novo BEFORE INSERT ON equipe_membros BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.update_equipe(conn, eid, {'nome':'Nome parcial'}, [novo], versao=before['versao'])
    assert db.get_equipe(conn, eid) == before
