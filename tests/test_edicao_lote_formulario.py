import database as db
from tests.forms import form_data
from tests.test_editar_lote import _fer, _seed_lote


def preparar():
    conn = db.get_conn()
    f1, f2, extra = [_fer(conn, n) for n in (601, 602, 603)]
    conn.commit()
    lote, mids = _seed_lote(conn, [f1, f2])
    db.create_documento_retirada(conn, list(mids.values()), 'Emissor')
    conn.close()
    return lote, mids, f1, f2, extra


def test_formulario_antigo_preserva_dados_sem_editar(client):
    lote, mids, f1, f2, extra = preparar()
    url = f'/movimentacoes/editar/{lote}'
    payload = form_data(client, url, {'adicionar_ids': str(extra), 'corrigir': str(mids[f2]),
                                     'justificativa': 'Ferramenta incluída por engano'})
    conn = db.get_conn()
    db.concluir_movimentacao(conn, mids[f1])
    response = client.post(url, data=payload)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'mudou após a abertura' in html
    assert f'value="{payload["versao"]}"' in html
    assert f'value="{extra}" selected' in html
    assert f'value="{mids[f2]}" checked' in html
    assert payload['justificativa'] in html
    assert db.get_ferramenta(conn, extra)['status'] == 'Disponível'
    assert db.get_ferramenta(conn, f2)['status'] == 'Em Uso'
    conn.close()


def test_reenvio_de_correcao_total_retorna_sucesso_sem_nova_versao(client):
    lote, mids, f1, f2, _ = preparar()
    url = f'/movimentacoes/editar/{lote}'
    payload = form_data(client, url, {'corrigir': [str(mids[f1]), str(mids[f2])],
                                     'justificativa': 'Saída inteira registrada por engano'})
    assert client.post(url, data=payload).status_code == 302
    assert client.post(url, data=payload).status_code == 302
    conn = db.get_conn()
    doc = db.get_documento_retirada(conn, mids[f1])
    assert doc['versao'] == 2 and doc['situacao'] == 'Anulado'
    assert doc['historico'][0]['justificativa'] == payload['justificativa']
    eventos = conn.execute("SELECT justificativa FROM movimentacao_eventos WHERE movimentacao_id IN (?,?) AND acao='Correção'", (mids[f1], mids[f2])).fetchall()
    assert len(eventos) == 2
    assert all(e['justificativa'] == payload['justificativa'] for e in eventos)
    conn.close()


def test_justificativa_obrigatoria_e_correcao_do_mesmo_formulario(client):
    lote, mids, f1, f2, _ = preparar()
    url = f'/movimentacoes/editar/{lote}'
    payload = form_data(client, url, {'corrigir': str(mids[f2])})
    response = client.post(url, data=payload)
    assert response.status_code == 200
    assert 'Explique a alteração' in response.get_data(as_text=True)
    payload['justificativa'] = 'Item marcado por engano na saída'
    assert client.post(url, data=payload).status_code == 302


def test_responsavel_inativado_impede_inclusao_sem_perder_selecao(client):
    lote, mids, f1, f2, extra = preparar()
    url = f'/movimentacoes/editar/{lote}'
    payload = form_data(client, url, {'adicionar_ids': str(extra), 'justificativa': 'Inclusão esquecida'})
    conn = db.get_conn()
    responsavel = db.get_lote(conn, lote)['responsavel_id']
    conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (responsavel,))
    conn.commit()
    response = client.post(url, data=payload)
    assert response.status_code == 200
    assert 'não está ativo' in response.get_data(as_text=True)
    assert f'value="{extra}" selected' in response.get_data(as_text=True)
    assert db.get_ferramenta(conn, extra)['status'] == 'Disponível'
    conn.close()


def test_sem_versao_ou_assinatura_nao_corrige(client):
    lote, mids, f1, f2, _ = preparar()
    url = f'/movimentacoes/editar/{lote}'
    for campo in ['versao', 'operacao_token']:
        payload = form_data(client, url, {'corrigir': str(mids[f2]), 'justificativa': 'Correção conferida'})
        payload.pop(campo)
        assert client.post(url, data=payload).status_code == 200
    conn = db.get_conn()
    assert db.get_ferramenta(conn, f2)['status'] == 'Em Uso'
    conn.close()
