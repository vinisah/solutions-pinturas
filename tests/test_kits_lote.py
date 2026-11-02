import pytest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import database as db
from exceptions import ValidationError
from services.kits import retirar_lote


def preparar(conn):
    eid = db.insert_estoque(conn, {'produto': 'Item lote', 'quantidade': 10})
    fid = conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Responsável','Ativo')").lastrowid
    oid = conn.execute("INSERT INTO obras(nome,status) VALUES ('Obra lote','Em Andamento')").lastrowid
    kid = conn.execute("INSERT INTO kits(nome,status) VALUES ('Kit lote','Disponível')").lastrowid
    conn.execute("INSERT INTO kit_itens(kit_id,tipo,item_id,item_nome,quantidade) VALUES (?,'Estoque',?,'Item lote',4)", (kid,eid))
    conn.commit()
    return eid, fid, oid, kid


def test_falha_em_unidade_final_desfaz_lote(conn):
    eid, fid, oid, kid = preparar(conn)
    with pytest.raises(ValidationError):
        retirar_lote(conn, [(kid, 3)], fid, oid, 'Maria', 'lote')
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10
    assert not conn.execute('SELECT 1 FROM kit_retiradas WHERE kit_id=?', (kid,)).fetchone()
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='lote'").fetchone()


def test_reenvio_nao_repete_lote(conn):
    eid, fid, oid, kid = preparar(conn)
    first = retirar_lote(conn, [(kid, 2)], fid, oid, 'Maria', 'lote')
    assert retirar_lote(conn, [(kid, 2)], fid, oid, 'Maria', 'lote') == first
    assert len(first['retiradas']) == 2
    assert db.get_estoque_item(conn, eid)['quantidade'] == 2
    for rid in first['retiradas']:
        movements = conn.execute('SELECT * FROM estoque_movimentos WHERE kit_retirada_id=?', (rid,)).fetchall()
        assert len(movements) == 1 and movements[0]['tipo'] == 'Saída'
        db.registrar_devolucao_kit(conn, rid, [{'item_id': eid, 'qtd_ok': 4}], 'Admin', aprovado=True)
        movements = conn.execute('SELECT * FROM estoque_movimentos WHERE kit_retirada_id=? ORDER BY id', (rid,)).fetchall()
        assert [m['tipo'] for m in movements] == ['Saída', 'Entrada']
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10


@pytest.mark.parametrize('quantity', ['0', '-1', '1,5', '101', 'abc'])
def test_quantidade_invalida_nao_e_ajustada_silenciosamente(conn, quantity):
    eid, fid, oid, kid = preparar(conn)
    with pytest.raises(ValidationError):
        retirar_lote(conn, [(kid, quantity)], fid, oid, 'Maria', 'lote')
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10


def test_kit_incompleto_exige_escolha_explicita(conn):
    eid, fid, oid, kid = preparar(conn)
    conn.execute("UPDATE estoque SET quantidade=0 WHERE id=?", (eid,))
    conn.execute("INSERT INTO kit_itens(kit_id,tipo,item_nome,quantidade) VALUES (?,'Avulso','Pincel',1)", (kid,))
    conn.commit()
    with pytest.raises(ValidationError):
        retirar_lote(conn, [(kid, 1)], fid, oid, 'Maria', 'lote')
    result = retirar_lote(conn, [(kid, 1)], fid, oid, 'Maria', 'lote', permitir_faltas=True)
    assert len(result['retiradas']) == 1 and len(result['faltas']) == 1
    assert db.get_kit_retirada(conn, result['retiradas'][0])['itens'][0]['item_nome'] == 'Pincel'


def test_reenvios_simultaneos_compartilham_resultado(conn):
    eid, fid, oid, kid = preparar(conn)
    barrier = Barrier(2)
    def enviar():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return retirar_lote(connection, [(kid, 2)], fid, oid, 'Maria', 'simultaneo')
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: enviar(), range(2)))
    assert results[0] == results[1]
    assert db.get_estoque_item(conn, eid)['quantidade'] == 2


@pytest.mark.parametrize('campo', ['kit', 'responsavel', 'obra'])
@pytest.mark.parametrize('invalido', [9223372036854775808, -1, 1.5, True, 'abc'])
def test_identificador_invalido_recusa_sem_gravar(conn, campo, invalido):
    eid, fid, oid, kid = preparar(conn)
    with pytest.raises(ValidationError):
        retirar_lote(conn, [(invalido if campo == 'kit' else kid, 1)],
                     invalido if campo == 'responsavel' else fid,
                     invalido if campo == 'obra' else oid, 'Maria', 'id-invalido')
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10
    assert not conn.execute('SELECT 1 FROM kit_retiradas WHERE kit_id=?', (kid,)).fetchone()
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='id-invalido'").fetchone()


@pytest.mark.parametrize('campo', ['kit_ids', 'responsavel_id', 'obra_id'])
def test_formulario_identificador_fora_do_limite_nao_causa_erro_interno(client, campo):
    from tests.forms import form_data
    conn = db.get_conn()
    try:
        eid, fid, oid, kid = preparar(conn)
        data = {'responsavel_id': str(fid), 'obra_id': str(oid),
                'kit_ids': str(kid), f'qtd_{kid}': '1'}
        data[campo] = '9223372036854775808'
        response = client.post('/kits/retirar', data=form_data(client, '/kits/retirar', data))
        assert response.status_code == 200
        assert 'Nenhuma nova retirada deste envio foi gravada' in response.get_data(as_text=True)
        assert db.get_estoque_item(conn, eid)['quantidade'] == 10
        assert not conn.execute('SELECT 1 FROM kit_retiradas WHERE kit_id=?', (kid,)).fetchone()
    finally:
        conn.close()


def test_formulario_preserva_selecao_apos_erro(client):
    from tests.forms import form_data
    conn = db.get_conn()
    eid, fid, oid, kid = preparar(conn)
    data = form_data(client, '/kits/retirar', {'responsavel_id': str(fid), 'obra_id': str(oid),
                                              'kit_ids': str(kid), f'qtd_{kid}': '3'})
    response = client.post('/kits/retirar', data=data)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert f'name="qtd_{kid}" value="3"' in html
    assert f'value="{kid}" checked' in html
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10
    data.pop('operacao_token')
    response = client.post('/kits/retirar', data=data)
    assert 'Reabra o formulário' in response.get_data(as_text=True)
    assert db.get_estoque_item(conn, eid)['quantidade'] == 10
    conn.close()
