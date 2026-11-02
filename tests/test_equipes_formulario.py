import re
import database as db
from tests.forms import form_data
from tests.test_equipes_transacionais import funcionario


def test_cadastro_reenvio_e_erro_preserva_selecao(client):
    conn = db.get_conn()
    try:
        fid = funcionario(conn)
        data = form_data(client, '/equipes/nova', {'nome':'Equipe envio único', 'membros':[str(fid)]})
        for _ in range(2):
            assert client.post('/equipes/nova', data=data).status_code == 302
        assert conn.execute("SELECT COUNT(*) FROM equipes WHERE nome='Equipe envio único'").fetchone()[0] == 1
        data = form_data(client, '/equipes/nova', {'nome':'', 'membros':[str(fid)], 'encarregado_id':str(fid), 'observacoes':'Manter texto'})
        html = client.post('/equipes/nova', data=data).get_data(as_text=True)
        assert 'Manter texto' in html
        assert re.search(fr'<input[^>]+id="m{fid}"[^>]+checked', html)
        assert f'<option value="{fid}" selected>' in html
    finally:
        conn.close()


def test_inativo_existente_visivel_e_preservado(client):
    conn = db.get_conn()
    try:
        fid = funcionario(conn)
        eid = db.insert_equipe(conn, {'nome':'Equipe histórica', 'encarregado_id':fid}, [fid])
        conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (fid,))
        conn.commit()
        url = f'/equipes/editar/{eid}'
        html = client.get(url).get_data(as_text=True)
        assert 'inativo ou indisponível' in html
        assert re.search(fr'<input[^>]+id="m{fid}"[^>]+checked', html)
        assert f'<option value="{fid}" selected>' in html
        data = form_data(client, url, {'nome':'Nome ajustado', 'membros':[str(fid)], 'encarregado_id':str(fid), 'ativo':'1'})
        assert client.post(url, data=data).status_code == 302
        equipe = db.get_equipe(conn, eid)
        assert equipe['encarregado_id'] == fid and len(equipe['membros']) == 1
    finally:
        conn.close()


def test_edicao_antiga_recusada_e_valores_mantidos(client):
    conn = db.get_conn()
    try:
        fid = funcionario(conn)
        eid = db.insert_equipe(conn, {'nome':'Equipe original'}, [fid])
        url = f'/equipes/editar/{eid}'
        data = form_data(client, url, {'nome':'Nome digitado', 'membros':[str(fid)]})
        db.update_equipe(conn, eid, {'nome':'Nome mais recente'})
        response = client.post(url, data=data)
        html = response.get_data(as_text=True)
        assert response.status_code == 200 and 'Nome digitado' in html and 'alterado' in html
        assert f'name="versao" value="{data["versao"]}"' in html
        assert db.get_equipe(conn, eid)['nome'] == 'Nome mais recente'
        data.pop('versao')
        assert 'Reabra o cadastro' in client.post(url, data=data).get_data(as_text=True)
    finally:
        conn.close()


def test_selecao_invalida_permanece_visivel_sem_criar(client):
    data = form_data(client, '/equipes/nova', {'nome':'Equipe inválida HTTP', 'membros':['abc'], 'encarregado_id':'9223372036854775808'})
    response = client.post('/equipes/nova', data=data)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Seleção indisponível: abc' in html
    assert 'Seleção indisponível: 9223372036854775808' in html
    conn = db.get_conn()
    try:
        assert not conn.execute("SELECT 1 FROM equipes WHERE nome='Equipe inválida HTTP'").fetchone()
    finally:
        conn.close()


def test_integrante_legado_inexistente_nao_desaparece_do_formulario(client):
    conn = db.get_conn()
    try:
        eid = db.insert_equipe(conn, {'nome':'Equipe com vínculo legado'})
        conn.execute('INSERT INTO equipe_membros(equipe_id,funcionario_id) VALUES (?,999999999)', (eid,))
        conn.commit()
        html = client.get(f'/equipes/editar/{eid}').get_data(as_text=True)
        assert 'Seleção indisponível: 999999999' in html
        assert re.search(r'<input[^>]+id="m999999999"[^>]+checked', html)
    finally:
        conn.close()
