import sqlite3
import pytest
import database as db
from services.diarios import FILHOS
from tests.test_diario import _obra, _func, _diario_completo


def preparar(conn):
    oid = _obra(conn)
    did = _diario_completo(conn, oid, _func(conn))
    conn.execute("INSERT INTO diario_pendencias(diario_id,descricao,prazo) VALUES (?,'Conferir pintura','2026-09-20')", (did,))
    conn.commit()
    snapshot = db._snapshot(conn,'diarios','id=?',(did,),children=[(t,'diario_id') for t in FILHOS])
    return did, snapshot


def arquivo(conn,did):
    return next(l for l in db.get_lixeira(conn,tipo='diario') if l['ref_id']==did)


def test_restaura_diario_completo_com_ids_numero_e_fotos(conn):
    did,before = preparar(conn)
    db.delete_diario(conn,did,'Conferente')
    lix=arquivo(conn,did)
    assert lix['excluido_por']=='Conferente'
    for t in FILHOS:
        assert not conn.execute(f'SELECT 1 FROM {t} WHERE diario_id=?',(did,)).fetchone()
    assert db.restaurar_lixeira(conn,lix['id'])==('diario',did)
    after=db._snapshot(conn,'diarios','id=?',(did,),children=[(t,'diario_id') for t in FILHOS])
    assert after['pai']['versao'] > before['pai']['versao']
    before['pai']['versao'] = after['pai']['versao']
    assert after==before


def test_falha_exclusao_desfaz_remocao_dos_filhos(conn):
    did,before=preparar(conn)
    conn.execute("CREATE TEMP TRIGGER impedir_diario BEFORE DELETE ON diarios BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.delete_diario(conn,did)
    assert db._snapshot(conn,'diarios','id=?',(did,),children=[(t,'diario_id') for t in FILHOS])==before
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='diario' AND ref_id=?",(did,)).fetchone()


def test_falha_restauracao_do_ultimo_grupo_desfaz_todos(conn):
    did,_=preparar(conn)
    db.delete_diario(conn,did)
    lix=arquivo(conn,did)
    conn.execute("CREATE TEMP TRIGGER impedir_foto BEFORE INSERT ON diario_fotos BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.restaurar_lixeira(conn,lix['id'])
    assert not db.get_diario(conn,did)
    for t in FILHOS:
        assert not conn.execute(f'SELECT 1 FROM {t} WHERE diario_id=?',(did,)).fetchone()
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?',(lix['id'],)).fetchone()


def test_numero_ocupado_preserva_arquivo(conn):
    did,before=preparar(conn)
    db.delete_diario(conn,did)
    lix=arquivo(conn,did)
    conn.execute('INSERT INTO diarios(numero,obra_id,data) VALUES (?,?,?)', (before['pai']['numero'],before['pai']['obra_id'],'2026-09-18'))
    conn.commit()
    with pytest.raises(db.ValidationError,match='número original'):
        db.restaurar_lixeira(conn,lix['id'])
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?',(lix['id'],)).fetchone()


def test_diario_arquivado_protege_obra_e_equipe(conn):
    did,before=preparar(conn)
    db.delete_diario(conn,did)
    with pytest.raises(db.ValidationError,match='lixeira'):
        db.delete_obra(conn,before['pai']['obra_id'])
    with pytest.raises(db.ValidationError,match='lixeira'):
        db.delete_equipe(conn,before['pai']['equipe_id'])
