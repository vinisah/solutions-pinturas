import database as db
from services.diarios import consultar_eventos
from tests.test_diario import _obra,_func,_diario_completo


def test_historico_preserva_revisao_apos_edicao_e_exclusao(client):
    conn=db.get_conn()
    try:
        oid=_obra(conn)
        did=_diario_completo(conn,oid,_func(conn))
        db.enviar_diario(conn,did,quem='Encarregado')
        db.pedir_correcao_diario(conn,did,'Revisor','Conferir <script>alert(1)</script>')
        db.replace_diario_filhos(conn,did,[{'descricao':'Texto posterior'}],[],[],[])
        db.delete_diario(conn,did)
        response=client.get('/diarios/historico',query_string={'diario':did})
        html=response.get_data(as_text=True)
        assert response.status_code==200
        for texto in ['Encarregado','Revisor','Pintura de fachada','Tinta acrílica','x.jpg','Enviado → Correção','&lt;script&gt;alert(1)&lt;/script&gt;']:
            assert texto in html
        assert 'Texto posterior' not in html
        assert '<script>alert(1)</script>' not in html
    finally:
        conn.close()


def test_paginacao_isola_diario_e_nao_repete_eventos(conn):
    did=_diario_completo(conn,_obra(conn),_func(conn))
    for _ in range(26):
        db.enviar_diario(conn,did)
        db.pedir_correcao_diario(conn,did,'Revisor','Conferir serviço')
    primeira,mais=consultar_eventos(conn,did)
    assert len(primeira)==50 and mais
    segunda,mais=consultar_eventos(conn,did,primeira[-1]['id'])
    assert len(segunda)==2 and not mais
    assert not {e['id'] for e in primeira}&{e['id'] for e in segunda}
    assert consultar_eventos(conn,9223372036854775807)==([],False)


def test_parametros_invalidos_e_consulta_vazia(client):
    for campo in ('diario','antes'):
        for valor in ('abc','-1','9223372036854775808'):
            assert client.get('/diarios/historico',query_string={campo:valor}).status_code==400
    assert 'Nenhum evento registrado' in client.get('/diarios/historico?diario=9223372036854775807').get_data(as_text=True)


def test_permissao_de_consulta(client_user):
    client,_,_=client_user
    conn=db.get_conn()
    try:
        conn.execute("UPDATE usuarios SET perm_diario=0,perm_visualizacao=1 WHERE username='comum'")
        conn.commit()
        assert client.get('/diarios/historico').status_code==200
        conn.execute("UPDATE usuarios SET perm_visualizacao=0 WHERE username='comum'")
        conn.commit()
        assert client.get('/diarios/historico').status_code==302
    finally:
        conn.close()
