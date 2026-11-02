import sqlite3
import pytest
import database as db


def preparar(conn):
    oid = db.insert_obra(conn, {'nome':'Obra recuperável','cliente':'Cliente teste'})
    db.insert_setor(conn, oid, {'nome':'Pavimento térreo', 'descricao':'Setor preservado'})
    setor = db.get_setores_obra(conn, oid)[0]
    return oid, setor


def test_restaura_obra_e_setor_com_identidades_originais(conn):
    oid, setor = preparar(conn)
    versao = db.get_obra(conn, oid)['versao']
    db.delete_obra(conn, oid, quem='Administrador teste')
    lix = next(l for l in db.get_lixeira(conn, tipo='obra') if l['ref_id'] == oid)
    assert lix['excluido_por'] == 'Administrador teste'
    assert not db.get_setores_obra(conn, oid)
    assert db.restaurar_lixeira(conn, lix['id'], quem='Restaurador teste') == ('obra', oid)
    assert db.get_setores_obra(conn, oid) == [{**setor,'versao':setor['versao']+1}]
    with pytest.raises(db.ValidationError, match='alterado'):
        db.delete_setor(conn,setor['id'],versao=setor['versao'])
    assert db.get_obra(conn, oid)['versao'] > versao
    with pytest.raises(db.ValidationError, match='alterado'):
        db.update_obra(conn, oid, {'nome':'Formulário anterior'}, versao=versao)
    evento = conn.execute("SELECT usuario FROM obra_eventos WHERE obra_id=? AND acao='Restauração'", (oid,)).fetchone()
    assert evento['usuario'] == 'Restaurador teste'


def test_pedido_vinculado_impede_exclusao_sem_apagar_referencia(conn):
    oid, setor = preparar(conn)
    pid = conn.execute("INSERT INTO pedidos (solicitante,obra,obra_id,status) VALUES ('Solicitante','Obra recuperável',?,'Pendente')", (oid,)).lastrowid
    conn.commit()
    with pytest.raises(db.ValidationError, match='pedidos vinculados'):
        db.delete_obra(conn, oid)
    assert conn.execute('SELECT obra_id FROM pedidos WHERE id=?', (pid,)).fetchone()[0] == oid
    assert db.get_setores_obra(conn, oid) == [setor]


def test_falha_na_exclusao_desfaz_lixeira_e_setores(conn):
    oid, setor = preparar(conn)
    conn.execute("CREATE TEMP TRIGGER impedir_exclusao_obra BEFORE DELETE ON obras BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.delete_obra(conn, oid)
    assert db.get_obra(conn, oid)
    assert db.get_setores_obra(conn, oid) == [setor]
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='obra' AND ref_id=?", (oid,)).fetchone()


def test_conflito_no_setor_preserva_arquivo_sem_restauracao_parcial(conn):
    oid, setor = preparar(conn)
    db.delete_obra(conn, oid)
    lix = next(l for l in db.get_lixeira(conn, tipo='obra') if l['ref_id'] == oid)
    outra = db.insert_obra(conn, {'nome':'Outra obra','cliente':'Cliente teste'})
    conn.execute('INSERT INTO obra_setores(id,obra_id,nome) VALUES (?,?,?)', (setor['id'], outra, 'Outro setor'))
    conn.commit()
    with pytest.raises(db.ValidationError, match='setor'):
        db.restaurar_lixeira(conn, lix['id'])
    assert not db.get_obra(conn, oid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lix['id'],)).fetchone()
    assert db.get_setores_obra(conn, outra)[0]['nome'] == 'Outro setor'
