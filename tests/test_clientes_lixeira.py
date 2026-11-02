import sqlite3
import pytest
import database as db


def arquivar_cliente(conn):
    cid = db.insert_cliente(conn, {'nome':'Cliente recuperável', 'telefone':'45 9999'})
    original = db.get_cliente(conn, cid)
    db.delete_cliente(conn, cid, 'Conferente')
    lix = next(l for l in db.get_lixeira(conn, tipo='cliente') if l['ref_id'] == cid)
    return cid, original, lix


def test_restaura_identidade_dados_e_invalida_formulario_antigo(conn):
    cid, original, lix = arquivar_cliente(conn)
    assert not db.get_cliente(conn, cid)
    assert lix['excluido_por'] == 'Conferente'
    assert db.restaurar_lixeira(conn, lix['id']) == ('cliente', cid)
    restored = db.get_cliente(conn, cid)
    assert restored == {**original, 'versao':original['versao'] + 1}
    with pytest.raises(db.ValidationError, match='alterado'):
        db.update_cliente(conn, cid, {'nome':'Formulário anterior'}, versao=original['versao'])
    assert not conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lix['id'],)).fetchone()


@pytest.mark.parametrize('arquivada', [False, True])
def test_obra_vinculada_inclusive_na_lixeira_impede_exclusao(conn, arquivada):
    cid = db.insert_cliente(conn, {'nome':'Cliente vinculado'})
    oid = db.insert_obra(conn, {'nome':'Obra vinculada', 'cliente':'Cliente vinculado', 'cliente_id':cid})
    if arquivada:
        db.delete_obra(conn, oid)
    with pytest.raises(db.ValidationError, match='vinculado'):
        db.delete_cliente(conn, cid)
    assert db.get_cliente(conn, cid)
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='cliente' AND ref_id=?", (cid,)).fetchone()
    if arquivada:
        lix = next(l for l in db.get_lixeira(conn, tipo='obra') if l['ref_id'] == oid)
        db.restaurar_lixeira(conn, lix['id'])
    assert db.get_obra(conn, oid)['cliente_id'] == cid


def test_falha_ao_excluir_desfaz_arquivo(conn):
    cid = db.insert_cliente(conn, {'nome':'Cliente protegido'})
    conn.execute("CREATE TEMP TRIGGER impedir_cliente BEFORE DELETE ON clientes BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.delete_cliente(conn, cid)
    assert db.get_cliente(conn, cid)
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='cliente' AND ref_id=?", (cid,)).fetchone()


def test_conflito_na_restauracao_preserva_cadastro_e_arquivo(conn):
    cid, _, lix = arquivar_cliente(conn)
    conn.execute('INSERT INTO clientes(id,nome) VALUES (?,?)', (cid,'Outro cadastro'))
    conn.commit()
    with pytest.raises(db.ValidationError, match='identificação original'):
        db.restaurar_lixeira(conn, lix['id'])
    assert db.get_cliente(conn, cid)['nome'] == 'Outro cadastro'
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lix['id'],)).fetchone()


def test_falha_ao_limpar_lixeira_desfaz_restauracao(conn):
    cid, _, lix = arquivar_cliente(conn)
    conn.execute("CREATE TEMP TRIGGER impedir_limpeza BEFORE DELETE ON lixeira BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.restaurar_lixeira(conn, lix['id'])
    assert not db.get_cliente(conn, cid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lix['id'],)).fetchone()
