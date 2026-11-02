import json
import pytest
import database as db


def preparar(conn):
    oid = db.insert_obra(conn, {'nome':'Obra do kit avulso','cliente':'Cliente teste'})
    db.insert_kit(conn, {'nome':'Kit avulso com obra'},
                  [{'tipo':'Avulso','item_id':None,'item_nome':'Balde avulso','quantidade':1}])
    kid = conn.execute("SELECT id FROM kits WHERE nome='Kit avulso com obra' ORDER BY id DESC").fetchone()[0]
    return oid, kid


def test_kit_avulso_preserva_vinculo_e_nome_historico(conn):
    oid, kid = preparar(conn)
    rid, faltas = db.retirar_kit(conn, kid, None, 'Responsável teste', 'Conferente', obra_id=oid)
    assert not faltas
    assert not conn.execute('SELECT 1 FROM estoque_movimentos WHERE kit_retirada_id=?', (rid,)).fetchone()
    db.update_obra(conn, oid, {'nome':'Novo nome cadastral'})
    retirada = db.get_kit_retirada(conn, rid)
    assert retirada['obra_id'] == oid
    assert retirada['obra_nome'] == 'Obra do kit avulso'
    with pytest.raises(db.ValidationError, match='retiradas de kits'):
        db.delete_obra(conn, oid)
    evento = conn.execute("SELECT depois_json FROM kit_historico WHERE retirada_id=? AND acao='Retirada'", (rid,)).fetchone()
    assert json.loads(evento[0])['obra_id'] == oid


@pytest.mark.parametrize('obra_id', ['abc', -1, '9223372036854775808', 999999999])
def test_obra_invalida_recusa_inclusive_kit_sem_estoque(conn, obra_id):
    _, kid = preparar(conn)
    with pytest.raises(db.ValidationError):
        db.retirar_kit(conn, kid, None, 'Responsável', 'Conferente', obra_id=obra_id)
    assert not conn.execute('SELECT 1 FROM kit_retiradas WHERE kit_id=?', (kid,)).fetchone()


def test_obra_aparece_na_lista_e_historico(client):
    conn = db.get_conn()
    oid, kid = preparar(conn)
    rid, _ = db.retirar_kit(conn, kid, None, 'Responsável', 'Conferente', obra_id=oid)
    conn.close()
    for url in ['/kits/movimentacoes', f'/kits/retiradas/{rid}']:
        response = client.get(url)
        assert response.status_code == 200
        assert 'Obra do kit avulso' in response.get_data(as_text=True)
