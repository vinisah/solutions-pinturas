from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import sqlite3
import pytest
import database as db
from brasil import agora_br
from services.diarios import ensure_schema
from tests.test_diario import _obra


def test_numero_nao_reutilizado_apos_exclusao_e_descarte(conn):
    oid=_obra(conn)
    did=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    numero=db.get_diario(conn,did)['numero']
    db.delete_diario(conn,did)
    lix=next(l for l in db.get_lixeira(conn,tipo='diario') if l['ref_id']==did)
    outro=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    assert db.get_diario(conn,outro)['numero']!=numero
    assert db.restaurar_lixeira(conn,lix['id'])==('diario',did)
    db.delete_diario(conn,outro)
    lix=next(l for l in db.get_lixeira(conn,tipo='diario') if l['ref_id']==outro)
    db.descartar_lixeira(conn,lix['id'])
    novo=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    assert int(db.get_diario(conn,novo)['numero'].split('-')[-1]) > int(numero.split('-')[-1])+1


def test_migracao_considera_ultimo_numero_arquivado(conn):
    oid=_obra(conn)
    numero=f'DIA-{agora_br().year}-8500'
    did=conn.execute('INSERT INTO diarios(numero,obra_id,data) VALUES (?,?,?)',(numero,oid,'2026-09-18')).lastrowid
    conn.commit()
    db.delete_diario(conn,did)
    ensure_schema(conn)
    conn.commit()
    novo=db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    assert db.get_diario(conn,novo)['numero']==f'DIA-{agora_br().year}-8501'


def test_criacao_simultanea_numera_sem_colisao(conn):
    oid=_obra(conn)
    barreira=Barrier(2)
    def criar(_):
        c=db.get_conn()
        try:
            barreira.wait(timeout=10)
            did=db.create_diario(c,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
            return db.get_diario(c,did)['numero']
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        numeros=list(pool.map(criar,range(2)))
    assert len(set(numeros))==2


def test_falha_na_gravacao_desfaz_reserva(conn):
    oid=_obra(conn)
    antes=[tuple(r) for r in conn.execute('SELECT * FROM diarios_sequencias ORDER BY ano')]
    conn.execute("CREATE TEMP TRIGGER impedir_criacao BEFORE INSERT ON diarios BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.create_diario(conn,{'obra_id':oid,'data':'2026-09-18'},'Conferente')
    assert [tuple(r) for r in conn.execute('SELECT * FROM diarios_sequencias ORDER BY ano')]==antes


def test_setor_de_outra_obra_recusado(conn):
    oid, outra=_obra(conn,'Obra A'),_obra(conn,'Obra B')
    sid=db.insert_setor(conn,outra,{'nome':'Setor B'})
    with pytest.raises(db.ValidationError,match='pertencente'):
        db.create_diario(conn,{'obra_id':oid,'setor_id':sid,'data':'2026-09-18'},'Conferente')
    assert not conn.execute('SELECT 1 FROM diarios WHERE obra_id=?',(oid,)).fetchone()
