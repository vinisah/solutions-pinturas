import sqlite3
import json
import pytest
import database as db
from tests.test_editar_lote import _fer, _seed_lote


def preparar(conn):
    f1, f2 = _fer(conn, 501), _fer(conn, 502)
    conn.commit()
    lote, mids = _seed_lote(conn, [f1, f2])
    db.create_documento_retirada(conn, list(mids.values()), 'Emissor original')
    return lote, mids, f1, f2


@pytest.mark.parametrize('status', [None, '', 'Legado'])
def test_correcao_preserva_item_incerto_no_comprovante(conn, status):
    lote, mids, f1, f2 = preparar(conn)
    original = db.get_documento_retirada(conn, mids[f1])
    conn.execute('UPDATE movimentacoes SET status=? WHERE id=?', (status, mids[f1]))
    conn.commit()
    db.editar_lote(conn, lote, corrigir=[mids[f2]], quem='Conferente',
                   justificativa='Segundo item incluído por engano')
    atual = db.get_documento_retirada(conn, mids[f1])
    assert atual['situacao'] == 'Vigente'
    assert atual['versao'] == 2
    assert json.loads(atual['mov_ids_json']) == [mids[f1]]
    assert json.loads(atual['itens_json'])[0]['ferramenta_id'] == f1
    anterior = conn.execute('SELECT snapshot_json FROM documento_retirada_revisoes '
                            'WHERE documento_id=? AND versao=1', (original['id'],)).fetchone()
    assert set(json.loads(json.loads(anterior[0])['mov_ids_json'])) == set(mids.values())
    assert db.get_lote(conn, lote)['status'] == 'A conferir'


def test_sincronizacao_avulsa_sem_status_preserva_comprovante(conn):
    lote, mids, f1, f2 = preparar(conn)
    doc = db.get_documento_retirada(conn, mids[f1])
    conn.execute('UPDATE movimentacoes SET lote_id=NULL,status=NULL WHERE id=?', (mids[f1],))
    db._sincronizar_documento_lote(conn, f'single-{mids[f1]}', doc['id'])
    atual = conn.execute('SELECT * FROM documentos_retirada WHERE id=?', (doc['id'],)).fetchone()
    assert atual['situacao'] == 'Vigente'
    assert json.loads(atual['mov_ids_json']) == [mids[f1]]


def test_falha_ao_preservar_versao_desfaz_lote_e_documento(conn):
    lote, mids, f1, f2 = preparar(conn)
    original = db.get_documento_retirada(conn, mids[f1])
    conn.execute('''CREATE TEMP TRIGGER falhar_revisao BEFORE INSERT ON documento_retirada_revisoes
        WHEN NEW.versao=2 BEGIN SELECT RAISE(ABORT,'falha simulada'); END''')
    with pytest.raises(sqlite3.IntegrityError):
        db.editar_lote(conn, lote, corrigir=[mids[f2]], quem='Revisor', justificativa='Conferencia do lote no teste')
    assert db.get_documento_retirada(conn, mids[f1]) == original
    assert db.get_lote(conn, lote)['em_campo'] == 2
    assert not conn.execute('SELECT 1 FROM documento_retirada_revisoes WHERE documento_id=?', (original['id'],)).fetchone()


def test_revisoes_e_anulacao_consultaveis_na_pagina(client):
    conn = db.get_conn()
    lote, mids, f1, f2 = preparar(conn)
    db.editar_lote(conn, lote, corrigir=[mids[f2]], quem='Conferente da revisão', justificativa='Conferencia do lote no teste')
    doc = db.get_documento_retirada(conn, mids[f1])
    assert doc['versao'] == 2
    assert doc['historico'][0]['usuario'] == 'Conferente da revisão'
    db.editar_lote(conn, lote, corrigir=[mids[f1]], quem='Conferente da anulação', justificativa='Conferencia do lote no teste')
    conn.close()
    url = f'/documento/retirada/{mids[f2]}'
    response = client.get(url + '?revisao=1')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'VERSÃO HISTÓRICA' in html
    assert 'ANULADO' in html
    assert 'EditTest 501' in html and 'EditTest 502' in html
    assert 'Conferente da anulação' in html
    assert '?revisao=1' in html
    assert client.get(url + '?revisao=abc').status_code == 400
    assert client.get(url + '?revisao=9999').status_code == 302


def test_pdf_historico_recebe_alerta_e_itens_da_versao(client, monkeypatch):
    import routes.movimentacoes as rotas
    conn = db.get_conn()
    lote, mids, f1, f2 = preparar(conn)
    db.editar_lote(conn, lote, corrigir=[mids[f2]], quem='Revisor', justificativa='Conferencia do lote no teste')
    capturado = {}
    def gerar(**kwargs):
        capturado.update(kwargs)
        return b'%PDF-1.4 teste'
    monkeypatch.setattr(rotas, 'build_nf_pdf', gerar)
    url = f'/documento/retirada/{mids[f2]}/pdf?revisao=1'
    response = client.get(url)
    assert response.status_code == 200
    assert capturado['titulo'] == 'Retirada (HISTÓRICO)'
    assert 'VERSÃO HISTÓRICA' in capturado['rodape']
    assert [linha[0] for linha in capturado['linhas']] == ['EditTest 501', 'EditTest 502']
    assert '_v1.pdf' in response.headers['Content-Disposition']
    db.editar_lote(conn, lote, corrigir=[mids[f1]], quem='Revisor', justificativa='Conferencia do lote no teste')
    assert client.get(url).status_code == 200
    assert capturado['titulo'] == 'Retirada (ANULADO)'
    conn.close()
