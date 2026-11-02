from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import database as db


def nova(conn):
    db.insert_categoria_ferramenta(conn, 'Ferramenta recuperável')
    return db.insert_ferramenta(conn, {'tipo': 'Ferramenta recuperável'})


@pytest.mark.parametrize('status', [None, '', 'Legado'])
def test_exclusao_recusa_movimentacao_incerta(conn, status):
    fid = nova(conn)
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    conn.execute('UPDATE movimentacoes SET status=? WHERE id=?', (status, mid))
    conn.execute("UPDATE ferramentas SET status='Disponível' WHERE id=?", (fid,))
    conn.commit()
    with pytest.raises(db.ValidationError, match='incerta'):
        db.delete_ferramenta(conn, fid)
    assert db.get_ferramenta(conn, fid)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == status
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()


@pytest.mark.parametrize('status', [None, '', 'Legado', 'Ativa'])
def test_restauracao_nao_disponibiliza_ferramenta_com_movimento_pendente(conn, status):
    fid = nova(conn)
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    db.concluir_movimentacao(conn, mid)
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()[0]
    conn.execute('UPDATE movimentacoes SET status=? WHERE id=?', (status, mid))
    conn.commit()
    with pytest.raises(db.ValidationError, match='pendente ou incerta'):
        db.restaurar_lixeira(conn, lid)
    assert not db.get_ferramenta(conn, fid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lid,)).fetchone()


@pytest.mark.parametrize('status', [None, '', 'Legado'])
def test_arquivo_incerto_nao_e_ignorado_quando_movimento_ja_existe(conn, status):
    import json
    fid = nova(conn)
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    db.concluir_movimentacao(conn, mid)
    db.delete_ferramenta(conn, fid)
    row = conn.execute("SELECT * FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()
    snap = json.loads(row['snapshot_json'])
    snap['filhos']['movimentacoes'][0]['status'] = status
    conn.execute('UPDATE lixeira SET snapshot_json=? WHERE id=?', (json.dumps(snap), row['id']))
    conn.commit()
    with pytest.raises(db.ValidationError, match='exige conferência'):
        db.restaurar_lixeira(conn, row['id'])
    assert not db.get_ferramenta(conn, fid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (row['id'],)).fetchone()


def test_exclusao_recusa_retirada_ativa_mesmo_com_status_inconsistente(conn):
    fid = nova(conn)
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    conn.execute("UPDATE ferramentas SET status='Disponível' WHERE id=?", (fid,))
    conn.commit()
    with pytest.raises(db.ValidationError, match='devolução'):
        db.delete_ferramenta(conn, fid)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == 'Ativa'
    assert db.get_ferramenta(conn, fid)
    assert not conn.execute("SELECT 1 FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()


def test_exclusao_e_restauracao_preservam_identidade_e_historico(conn):
    fid = nova(conn)
    db.insert_componente(conn, fid, {'nome': 'Mandril', 'quantidade': 2})
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    db.concluir_movimentacao(conn, mid)
    manut = db.insert_manutencao(conn, {'ferramenta_id': fid})
    db.concluir_manutencao(conn, manut, {'descricao': 'Revisão', 'responsavel': 'Oficina', 'custo': '12,50'})
    antes = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone())
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()[0]
    segundo = nova(conn)
    assert db.get_ferramenta(conn, segundo)['numero_tipo'] == 1
    with pytest.raises(db.ValidationError, match='identificação'):
        db.restaurar_lixeira(conn, lid)
    assert dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()) == antes
    db.delete_ferramenta(conn, segundo)
    assert db.restaurar_lixeira(conn, lid) == ('ferramenta', fid)
    assert dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()) == antes
    assert len(db.get_componentes(conn, fid)) == 1
    assert db.get_manutencao(conn, manut)['ferramenta_id'] == fid
    assert db.get_ferramenta(conn, fid)['numero_tipo'] == 1


def test_descartar_permite_reutilizar_numero_sem_reutilizar_identidade(conn):
    fid = nova(conn)
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE ref_id=? AND tipo='ferramenta'", (fid,)).fetchone()[0]
    db.descartar_lixeira(conn, lid)
    segundo = nova(conn)
    assert segundo != fid
    assert db.get_ferramenta(conn, segundo)['numero_tipo'] == 1


def test_restauracoes_simultaneas_nao_duplicam(conn):
    fid = nova(conn)
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE ref_id=? AND tipo='ferramenta'", (fid,)).fetchone()[0]
    barrier = Barrier(2)
    def restaurar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.restaurar_lixeira(connection, lid)
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: restaurar(), range(2)))
    assert resultados.count(('ferramenta', fid)) == 1
    assert resultados.count(None) == 1


def test_conflito_de_numero_preserva_lixeira(conn):
    fid = nova(conn)
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE ref_id=? AND tipo='ferramenta'", (fid,)).fetchone()[0]
    outro = nova(conn)
    conn.execute('UPDATE ferramentas SET numero_tipo=1 WHERE id=?', (outro,))
    conn.commit()
    with pytest.raises(db.ValidationError, match='identificação'):
        db.restaurar_lixeira(conn, lid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (lid,)).fetchone()
    assert not db.get_ferramenta(conn, fid)


def test_restauracao_de_arquivo_antigo_recupera_movimento_encerrado(conn):
    fid = nova(conn)
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra antiga'})
    db.concluir_movimentacao(conn, mid)
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE ref_id=? AND tipo='ferramenta'", (fid,)).fetchone()[0]
    # Versões antigas guardavam o evento somente no arquivo da lixeira.
    conn.execute('DELETE FROM movimentacoes WHERE id=?', (mid,))
    conn.commit()
    db.restaurar_lixeira(conn, lid)
    row = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()
    assert row['ferramenta_id'] == fid
    assert row['status'] == 'Concluída'
    assert row['destino'] == 'Obra antiga'


def test_arquivo_legado_com_manutencao_aberta_nao_e_restaurado(conn):
    import json
    fid = nova(conn)
    db.delete_ferramenta(conn, fid)
    row = conn.execute("SELECT * FROM lixeira WHERE ref_id=? AND tipo='ferramenta'", (fid,)).fetchone()
    snap = json.loads(row['snapshot_json'])
    snap['filhos']['manutencoes'] = [{'status': 'Em Manutenção'}]
    conn.execute('UPDATE lixeira SET snapshot_json=? WHERE id=?', (json.dumps(snap), row['id']))
    conn.commit()
    with pytest.raises(db.ValidationError, match='manutenção aberta'):
        db.restaurar_lixeira(conn, row['id'])
    assert not db.get_ferramenta(conn, fid)
    assert conn.execute('SELECT 1 FROM lixeira WHERE id=?', (row['id'],)).fetchone()
