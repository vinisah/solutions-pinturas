import pytest
import database as db
from services.movimentacoes import versao_lote
from tests.test_movimentacoes_devolucao import saida
from tests.forms import form_data, post_form


def test_conferencia_antiga_recusa_inclusao_posterior(conn):
    fid, mid = saida(conn)
    versao = versao_lote(db.get_lote(conn, 'lote-teste'))
    saida(conn)
    with pytest.raises(db.ValidationError, match='mudou'):
        db.devolver_lote(conn, 'lote-teste', [mid], versao=versao, chave='antiga')
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'


def test_reenvio_preserva_resultado_sem_repetir_evento(conn):
    fid, mid = saida(conn)
    saida(conn)
    versao = versao_lote(db.get_lote(conn, 'lote-teste'))
    assert db.devolver_lote(conn, 'lote-teste', [mid], versao=versao, chave='reenvio') == (1,1)
    novo = db.insert_movimentacao(conn, {'ferramenta_id':fid,'destino':'Outra obra','lote_id':'novo'})
    assert db.devolver_lote(conn, 'lote-teste', [mid], versao=versao, chave='reenvio') == (1,1)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(novo,)).fetchone()[0] == 'Ativa'
    assert conn.execute('SELECT COUNT(*) FROM movimentacao_eventos WHERE movimentacao_id=?',(mid,)).fetchone()[0] == 1


def test_caminho_legado_exige_conferencia_e_token(client, csrf_token):
    conn = db.get_conn()
    fid, mid = saida(conn, lote=None)
    conn.close()
    resposta = client.post(f'/movimentacoes/concluir/{mid}', data={'csrf_token':csrf_token})
    assert resposta.location.endswith(f'/movimentacoes/devolver/single-{mid}')
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    conn.close()
    url = resposta.location
    assert client.post(url, data={'csrf_token':csrf_token,'voltou':[str(mid)]}).status_code == 200
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    conn.close()
    assert post_form(client, url, data={'voltou':[str(mid)]}).status_code == 302
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['status'] == 'Disponível'
    conn.close()


def test_tela_desatualizada_mantem_versao_antiga_ate_reabrir(client):
    conn = db.get_conn()
    _, mid = saida(conn)
    url = '/movimentacoes/devolver/lote-teste'
    form = form_data(client, url, {'voltou':[str(mid)]})
    saida(conn)
    conn.close()
    resposta = client.post(url, data=form)
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'mudou' in html
    assert f'value="{form["versao"]}"' in html
