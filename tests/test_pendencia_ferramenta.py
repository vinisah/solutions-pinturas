import sqlite3
import pytest
import database as db
from services.movimentacoes import pendencia_atual, marcar_pendencia
from tests.test_editar_lote import _fer, _seed_lote
from tests.forms import form_data


def preparar(conn):
    fid = _fer(conn, 801)
    conn.commit()
    _, mids = _seed_lote(conn, [fid])
    return fid, mids[fid]


def test_falha_no_evento_desfaz_marcacao(conn):
    fid, mid = preparar(conn)
    conn.execute("CREATE TEMP TRIGGER falhar_pendencia BEFORE INSERT ON movimentacao_eventos BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        marcar_pendencia(conn, fid, True, justificativa='Conferência sem recebimento')
    assert not conn.execute('SELECT nao_devolvida FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0]


def test_reenvio_antigo_nao_marca_nova_retirada(conn):
    fid, mid = preparar(conn)
    _, versao = pendencia_atual(conn, fid)
    opcoes = {'justificativa': 'Não recebida', 'quem': 'Conferente', 'versao': versao, 'chave': 'pendencia-reenvio'}
    assert marcar_pendencia(conn, fid, True, **opcoes)
    db.concluir_movimentacao(conn, mid)
    _, novos = _seed_lote(conn, [fid])
    assert marcar_pendencia(conn, fid, True, **opcoes)
    assert not conn.execute('SELECT nao_devolvida FROM movimentacoes WHERE id=?', (novos[fid],)).fetchone()[0]
    eventos = conn.execute("SELECT * FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Pendência registrada'", (mid,)).fetchall()
    assert len(eventos) == 1 and eventos[0]['usuario'] == 'Conferente'


def test_formulario_antigo_nao_age_apos_nova_saida(client):
    conn = db.get_conn()
    fid, mid = preparar(conn)
    url = f'/ferramentas/{fid}/nao-devolvida'
    payload = form_data(client, url, {'valor': '1', 'justificativa': 'Conferência anterior'})
    assert not conn.execute('SELECT nao_devolvida FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0]
    db.concluir_movimentacao(conn, mid)
    _, novos = _seed_lote(conn, [fid])
    response = client.post(url, data=payload)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'mudou após a abertura' in html
    assert payload['justificativa'] in html
    assert f'value="{payload["versao"]}"' in html
    assert not conn.execute('SELECT nao_devolvida FROM movimentacoes WHERE id=?', (novos[fid],)).fetchone()[0]
    conn.close()


def test_nao_escolhe_entre_duas_retiradas_ativas(conn):
    fid, _ = preparar(conn)
    conn.execute("INSERT INTO movimentacoes (ferramenta_id,origem,destino,data,status) VALUES (?,'Depósito','Obra','2026-09-18','Ativa')", (fid,))
    conn.commit()
    with pytest.raises(db.ValidationError, match='mais de uma'):
        marcar_pendencia(conn, fid, True, justificativa='Conferência')


def test_remocao_exige_motivo_e_registra_historico(client):
    conn = db.get_conn()
    fid, mid = preparar(conn)
    marcar_pendencia(conn, fid, True, justificativa='Pendente')
    url = f'/ferramentas/{fid}/nao-devolvida'
    payload = form_data(client, url, {'valor': '0'})
    assert client.post(url, data=payload).status_code == 200
    payload['justificativa'] = 'Sinalização duplicada corrigida'
    assert client.post(url, data=payload).status_code == 302
    evento = conn.execute("SELECT justificativa FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Pendência removida'", (mid,)).fetchone()
    assert evento['justificativa'] == payload['justificativa']
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    conn.close()
