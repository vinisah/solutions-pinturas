import json
import database as db
from services.movimentacoes import consultar_eventos
from tests.test_editar_lote import _fer, _seed_lote


def test_lote_corrigido_sem_comprovante_mantem_historico_consultavel(client):
    conn = db.get_conn()
    fid = _fer(conn, 701)
    conn.commit()
    lote, mids = _seed_lote(conn, [fid])
    db.editar_lote(conn, lote, corrigir=[mids[fid]], quem='Conferente histórico',
                   justificativa='Item lançado por engano <script>alert(1)</script>')
    assert not db.get_lote(conn, lote)
    conn.close()
    response = client.get('/movimentacoes/historico', query_string={'lote': lote})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Conferente histórico' in html
    assert 'EditTest 701' in html
    assert 'Ativa → Corrigida' in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert '<script>alert(1)</script>' not in html


def test_paginacao_nao_repete_eventos_nem_mistura_lotes(conn):
    fid = _fer(conn, 711)
    conn.commit()
    lote, mids = _seed_lote(conn, [fid])
    for n in range(53):
        conn.execute('''INSERT INTO movimentacao_eventos
            (movimentacao_id,acao,usuario,criado_em,antes_json,depois_json)
            VALUES (?,'Consulta de teste','Conferente','2026-09-18T15:30:00-03:00','{}',?)''',
            (mids[fid], json.dumps({'ferramenta_desc': 'Paginação', 'status': 'Ativa'})))
    conn.commit()
    primeira, tem_mais = consultar_eventos(conn, lote_id=lote)
    assert len(primeira) == 50 and tem_mais
    segunda, tem_mais = consultar_eventos(conn, lote_id=lote, antes=primeira[-1]['id'])
    assert len(segunda) == 3 and not tem_mais
    assert not {e['id'] for e in primeira} & {e['id'] for e in segunda}
    assert consultar_eventos(conn, lote_id='lote-inexistente') == ([], False)


def test_consulta_respeita_permissoes_e_oculta_acoes(client_user):
    client, _, _ = client_user
    conn = db.get_conn()
    conn.execute("UPDATE usuarios SET perm_movimentacoes=0,perm_visualizacao=1 WHERE username='comum'")
    conn.commit()
    assert client.get('/movimentacoes/historico').status_code == 200
    html = client.get('/movimentacoes').get_data(as_text=True)
    assert '/movimentacoes/historico' in html
    assert 'href="/movimentacoes/nova"' not in html
    assert 'href="/exportar/movimentacoes"' not in html
    conn.execute("UPDATE usuarios SET perm_visualizacao=0 WHERE username='comum'")
    conn.commit()
    assert client.get('/movimentacoes/historico').status_code == 302
    conn.close()


def test_cursor_invalido_e_tela_vazia(client):
    assert client.get('/movimentacoes/historico?antes=abc').status_code == 400
    assert client.get('/movimentacoes/historico?antes=9223372036854775808').status_code == 400
    html = client.get('/movimentacoes/historico?lote=sem-eventos').get_data(as_text=True)
    assert 'Nenhum evento registrado' in html
