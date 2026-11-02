from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import sqlite3
import pytest
import database as db
from services.movimentacoes import retirar_lote


def ferramentas(conn, quantidade=2):
    db.insert_categoria_ferramenta(conn, 'Comprovante atômico')
    conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Conferente atômico','Ativo')")
    conn.commit()
    return [db.insert_ferramenta(conn, {'tipo': 'Comprovante atômico'}) for _ in range(quantidade)]


def dados(conn):
    return {'destino': 'Obra de teste', 'data': '2026-09-18', 'responsavel_id': conn.execute("SELECT id FROM funcionarios WHERE nome='Conferente atômico' LIMIT 1").fetchone()[0]}


def test_falha_de_emissao_desfaz_retirada_inteira(conn):
    ids = ferramentas(conn)
    conn.execute("CREATE TRIGGER falha_comprovante BEFORE INSERT ON documentos_retirada BEGIN SELECT RAISE(ABORT,'emissão indisponível'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match='emissão indisponível'):
        retirar_lote(conn, ids, dados(conn), 'Administrador')
    for fid in ids:
        assert db.get_ferramenta(conn, fid)['status'] == 'Disponível'
        assert not conn.execute('SELECT 1 FROM movimentacoes WHERE ferramenta_id=?', (fid,)).fetchone()
    assert not conn.execute("SELECT 1 FROM movimentacao_eventos WHERE usuario='Administrador'").fetchone()


def test_ultima_ferramenta_indisponivel_desfaz_primeira(conn):
    ids = ferramentas(conn)
    db.insert_manutencao(conn, {'ferramenta_id': ids[1]})
    antes = conn.execute('SELECT COUNT(*) FROM documentos_retirada').fetchone()[0]
    with pytest.raises(db.ValidationError, match='disponível'):
        retirar_lote(conn, ids, dados(conn), 'Administrador')
    assert db.get_ferramenta(conn, ids[0])['status'] == 'Disponível'
    assert not conn.execute('SELECT 1 FROM movimentacoes WHERE ferramenta_id=?', (ids[0],)).fetchone()
    assert conn.execute('SELECT COUNT(*) FROM documentos_retirada').fetchone()[0] == antes


def test_lote_e_documento_contem_exatamente_as_ferramentas(conn):
    ids = ferramentas(conn)
    movs, numero = retirar_lote(conn, ids, {**dados(conn), 'origem': 'Origem adulterada'}, 'Conferente')
    doc = db.get_documento_retirada(conn, movs[1])
    assert doc['numero'] == numero
    assert doc['mov_ids'] == movs
    assert {i['ferramenta_id'] for i in doc['itens']} == set(ids)
    assert all(i['origem'] == 'Depósito' for i in doc['itens'])
    assert len({conn.execute('SELECT lote_id FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] for mid in movs}) == 1


def test_lotes_simultaneos_emitem_numeros_distintos(conn):
    ids = ferramentas(conn)
    barrier = Barrier(2)
    def retirar(fid):
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return retirar_lote(connection, [fid], dados(connection), 'Conferente')[1]
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        numeros = list(pool.map(retirar, ids))
    assert len(set(numeros)) == 2


def test_reemitir_por_membro_do_grupo_retorna_documento_original(conn):
    ids = ferramentas(conn)
    movs, numero = retirar_lote(conn, ids, dados(conn), 'Conferente')
    antes = conn.execute('SELECT COUNT(*) FROM documentos_retirada').fetchone()[0]
    assert db.create_documento_retirada(conn, movs[1], 'Conferente') == numero
    assert db.create_documento_retirada(conn, list(reversed(movs)), 'Conferente') == numero
    assert conn.execute('SELECT COUNT(*) FROM documentos_retirada').fetchone()[0] == antes


def test_comprovante_nao_omite_id_inexistente(conn):
    fid = ferramentas(conn, 1)[0]
    mid = db.insert_movimentacao(conn, {**dados(conn), 'ferramenta_id': fid})
    with pytest.raises(db.ValidationError, match='inexistente'):
        db.create_documento_retirada(conn, [mid, 9999999], 'Conferente')
    assert not db.get_documento_retirada(conn, mid)


def test_comprovante_nao_mistura_destinos(conn):
    ids = ferramentas(conn)
    mids = [db.insert_movimentacao(conn, {**dados(conn), 'ferramenta_id': fid, 'destino': destino})
            for fid, destino in zip(ids, ['Obra A', 'Obra B'])]
    with pytest.raises(db.ValidationError, match='mesmo responsável'):
        db.create_documento_retirada(conn, mids, 'Conferente')
    assert not db.get_documento_retirada(conn, mids[0])
