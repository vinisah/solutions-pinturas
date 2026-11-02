import database as db
from services.obras import consultar_eventos


def test_historico_obra_excluida_mantem_dados_e_formato_brasileiro(client):
    conn = db.get_conn()
    try:
        oid = db.insert_obra(conn, {'nome':'Obra <script>alert(1)</script>', 'cliente':'Cliente',
                                   'valor':'1.234,56', 'data_inicio':'2026-09-18'}, quem='Maria')
        db.update_obra(conn, oid, {'valor':'2.345,67'}, quem='João')
        db.delete_obra(conn, oid, quem='Administrador')
        response = client.get('/obras/historico', query_string={'obra':oid})
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        for texto in ['Maria', 'João', 'Administrador', 'Exclusão para lixeira',
                      '1.234,56', '2.345,67', '18/09/2026', '&lt;script&gt;alert(1)&lt;/script&gt;']:
            assert texto in html
        assert '<script>alert(1)</script>' not in html
        assert not db.get_obra(conn, oid)
    finally:
        conn.close()


def test_paginacao_separa_obras_sem_repetir_eventos(conn):
    oid = db.insert_obra(conn, {'nome':'Obra paginada', 'cliente':'Cliente'})
    outro = db.insert_obra(conn, {'nome':'Outra obra', 'cliente':'Cliente'})
    for n in range(51):
        db.update_obra(conn, oid, {'observacoes':str(n)}, quem='Conferente')
    primeira, mais = consultar_eventos(conn, oid)
    assert mais and len(primeira) == 50
    segunda, mais = consultar_eventos(conn, oid, primeira[-1]['id'])
    assert not mais and len(segunda) == 2
    assert not {e['id'] for e in primeira} & {e['id'] for e in segunda}
    assert {e['obra_id'] for e in primeira + segunda} == {oid}
    assert len(consultar_eventos(conn, outro)[0]) == 1


def test_filtros_invalidos_e_consulta_vazia(client):
    for campo in ['obra', 'antes']:
        for valor in ['abc', '-1', '0', '9223372036854775808']:
            assert client.get('/obras/historico', query_string={campo:valor}).status_code == 400
    html = client.get('/obras/historico?obra=9223372036854775807').get_data(as_text=True)
    assert 'Nenhum evento registrado' in html


def test_historico_exige_mesma_permissao_do_cadastro(client_user):
    client, _, _ = client_user
    conn = db.get_conn()
    try:
        conn.execute("UPDATE usuarios SET perm_obras=0,perm_visualizacao=1 WHERE username='comum'")
        conn.commit()
        assert client.get('/obras/historico').status_code == 302
        conn.execute("UPDATE usuarios SET perm_obras=1 WHERE username='comum'")
        conn.commit()
        assert client.get('/obras/historico').status_code == 200
        assert '/obras/historico' in client.get('/obras').get_data(as_text=True)
    finally:
        conn.close()
