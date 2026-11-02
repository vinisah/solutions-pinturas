import pytest
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import database as db
from tests.forms import form_data


@pytest.mark.parametrize('campo,valor', [('valor','abc'), ('valor','nan'), ('valor','-10'),
    ('valor','1,234'), ('status','Finalizada'), ('cliente_id','abc'),
    ('cliente_id','9223372036854775808'), ('equipe_id','999999999'), ('nome',' '), ('cliente','')])
def test_entrada_invalida_nao_grava(conn, campo, valor):
    antes = conn.execute('SELECT COUNT(*) FROM obras').fetchone()[0]
    with pytest.raises(db.ValidationError):
        db.insert_obra(conn, {**{'nome':'Obra de teste','cliente':'Cliente de teste'}, campo:valor})
    assert conn.execute('SELECT COUNT(*) FROM obras').fetchone()[0] == antes


def test_vinculo_inativo_existente_e_preservado_mas_novo_e_recusado(conn):
    cid = db.insert_cliente(conn, {'nome':'Cliente vinculado'})
    eid = db.insert_equipe(conn, {'nome':'Equipe vinculada'})
    dados = {'nome':'Obra vinculada','cliente':'Cliente vinculado','cliente_id':cid,'equipe_id':eid}
    oid = db.insert_obra(conn, dados)
    conn.execute('UPDATE clientes SET ativo=0 WHERE id=?', (cid,))
    conn.execute('UPDATE equipes SET ativo=0 WHERE id=?', (eid,))
    conn.commit()
    db.update_obra(conn, oid, {'observacoes':'Anotação preservando o vínculo'})
    assert db.get_obra(conn, oid)['cliente_id'] == cid
    with pytest.raises(db.ValidationError, match='inativo'):
        db.insert_obra(conn, {**dados, 'nome':'Outra obra'})


def test_reenvio_cadastro_e_valor_brasileiro(client):
    url = '/obras/nova'
    dados = form_data(client, url, {'nome':'Obra monetária','cliente':'Cliente de teste', 'valor':'R$ 1.234,56'})
    assert client.post(url, data=dados).status_code == 302
    assert client.post(url, data=dados).status_code == 302
    conn = db.get_conn()
    rows = conn.execute("SELECT * FROM obras WHERE nome='Obra monetária'").fetchall()
    assert len(rows) == 1 and rows[0]['valor'] == 1234.56
    html = client.get(f'/obras/editar/{rows[0]["id"]}').get_data(as_text=True)
    assert 'value="1.234,56"' in html
    conn.close()


def test_edicao_desatualizada_preserva_dados_sem_sobrescrever(client):
    conn = db.get_conn()
    oid = db.insert_obra(conn, {'nome':'Obra concorrente','cliente':'Cliente teste'})
    url = f'/obras/editar/{oid}'
    primeiro = form_data(client, url, {'nome':'Nome atual','cliente':'Cliente teste'})
    segundo = form_data(client, url, {'nome':'Nome antigo','cliente':'Cliente teste', 'valor':'1.500,50'})
    assert client.post(url, data=primeiro).status_code == 302
    response = client.post(url, data=segundo)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'alterado após a abertura' in html
    assert 'value="Nome antigo"' in html and 'value="1.500,50"' in html
    assert db.get_obra(conn, oid)['nome'] == 'Nome atual'
    assert conn.execute("SELECT COUNT(*) FROM obra_eventos WHERE obra_id=? AND acao='Edição'", (oid,)).fetchone()[0] == 1
    conn.close()


def test_vinculo_desativado_aparece_selecionado_no_formulario(client):
    conn = db.get_conn()
    cid = db.insert_cliente(conn, {'nome':'Cliente arquivado'})
    oid = db.insert_obra(conn, {'nome':'Obra mantida','cliente':'Cliente arquivado','cliente_id':cid})
    conn.execute('UPDATE clientes SET ativo=0 WHERE id=?', (cid,))
    conn.commit()
    conn.close()
    html = client.get(f'/obras/editar/{oid}').get_data(as_text=True)
    assert 'selected>Cliente arquivado (inativo)' in html


def test_falha_no_historico_desfaz_edicao(conn):
    oid = db.insert_obra(conn, {'nome':'Obra antes','cliente':'Cliente teste'})
    conn.execute("CREATE TEMP TRIGGER falha_obra BEFORE INSERT ON obra_eventos BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.update_obra(conn, oid, {'nome':'Nome que deve voltar'})
    assert db.get_obra(conn, oid)['nome'] == 'Obra antes'


def test_cadastro_simultaneo_mesma_chave_cria_uma_obra(conn):
    barreira = Barrier(2)
    def criar():
        connection = db.get_conn()
        try:
            barreira.wait(timeout=10)
            return db.insert_obra(connection, {'nome':'Obra simultânea','cliente':'Cliente teste'}, chave='obra-concorrente')
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: criar(), range(2)))
    assert ids[0] == ids[1]
    assert conn.execute("SELECT COUNT(*) FROM obras WHERE nome='Obra simultânea'").fetchone()[0] == 1
