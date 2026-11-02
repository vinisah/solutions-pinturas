import pytest
import database as db
from exceptions import ValidationError
from tests.test_diario import _obra, _func


def diario(conn):
    return db.create_diario(conn, {'obra_id': _obra(conn), 'data': '2026-09-18'}, 'Conferente')


def gravar(conn, did, fid, nome):
    db.replace_diario_filhos(conn, did, [], [{'funcionario_id': fid, 'nome': nome}], [], [])


def test_nome_de_outra_pessoa_nao_pode_usar_vinculo(conn):
    did, fid = diario(conn), _func(conn, 'Pessoa correta')
    gravar(conn, did, fid, 'Pessoa correta')
    antes = db.get_diario(conn, did)
    with pytest.raises(ValidationError, match='nome'):
        gravar(conn, did, fid, 'Outra pessoa')
    assert db.get_diario(conn, did) == antes


def test_funcionario_inexistente_nao_pode_ser_incluido(conn):
    did = diario(conn)
    with pytest.raises(ValidationError, match='funcionário'):
        gravar(conn, did, 9223372036854775807, 'Pessoa')
    assert db.get_diario(conn, did)['efetivo'] == []


def test_novo_vinculo_inativo_recusado(conn):
    did, fid = diario(conn), _func(conn, 'Pessoa inativa')
    conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (fid,))
    conn.commit()
    with pytest.raises(ValidationError, match='ativo'):
        gravar(conn, did, fid, 'Pessoa inativa')


def test_nome_historico_e_inativo_existente_preservados(conn):
    did, fid = diario(conn), _func(conn, 'Nome anterior')
    gravar(conn, did, fid, 'Nome anterior')
    conn.execute("UPDATE funcionarios SET nome='Nome atualizado',status='Inativo' WHERE id=?", (fid,))
    conn.commit()
    gravar(conn, did, fid, 'Nome anterior')
    assert db.get_diario(conn, did)['efetivo'][0]['nome'] == 'Nome anterior'


def test_vinculo_legado_ausente_preservado_sem_permitir_outro_nome(conn):
    did = diario(conn)
    conn.execute('INSERT INTO diario_efetivo(diario_id,funcionario_id,nome) VALUES (?,?,?)',
                 (did, 9223372036854775807, 'Nome histórico'))
    conn.commit()
    gravar(conn, did, 9223372036854775807, 'Nome histórico')
    with pytest.raises(ValidationError):
        gravar(conn, did, 9223372036854775807, 'Outra pessoa')


def test_nome_avulso_permanece_disponivel(conn):
    did = diario(conn)
    gravar(conn, did, None, 'Visitante da obra')
    pessoa = db.get_diario(conn, did)['efetivo'][0]
    assert pessoa['nome'] == 'Visitante da obra'
    assert pessoa['funcionario_id'] is None


def test_duplicacao_atualiza_nome_do_cadastro_sem_mudar_original(conn):
    did, fid = diario(conn), _func(conn, 'Nome anterior')
    gravar(conn, did, fid, 'Nome anterior')
    conn.execute("UPDATE funcionarios SET nome='Nome atual' WHERE id=?", (fid,))
    conn.commit()
    novo = db.duplicar_diario(conn, did, 'Conferente')
    assert db.get_diario(conn, did)['efetivo'][0]['nome'] == 'Nome anterior'
    assert db.get_diario(conn, novo)['efetivo'][0]['nome'] == 'Nome atual'


def test_duplicacao_com_inativo_recusada_sem_criar_diario(conn):
    did, fid = diario(conn), _func(conn, 'Pessoa')
    gravar(conn, did, fid, 'Pessoa')
    conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (fid,))
    conn.commit()
    antes = conn.execute('SELECT COUNT(*) FROM diarios').fetchone()[0]
    with pytest.raises(ValidationError, match='ativo'):
        db.duplicar_diario(conn, did, 'Conferente')
    assert conn.execute('SELECT COUNT(*) FROM diarios').fetchone()[0] == antes
