"""Menos trabalho repetido, preservando revogação e visibilidade histórica."""
from contextlib import closing
from unittest.mock import patch

import pytest
import database as db
from services import epi


@pytest.mark.parametrize('url', ['/ferramentas', '/estoque/epis', '/setup', '/api/estoque'])
def test_atividade_gravada_uma_vez_por_requisicao(client, url):
    with patch.object(db, 'update_session_heartbeat', wraps=db.update_session_heartbeat) as heartbeat:
        assert client.get(url).status_code == 200
        assert heartbeat.call_count == 1


def test_ping_grava_atividade_uma_vez(client, csrf_token):
    with patch.object(db, 'update_session_heartbeat', wraps=db.update_session_heartbeat) as heartbeat:
        assert client.post('/api/ping', data={'csrf_token':csrf_token}).status_code == 200
        assert heartbeat.call_count == 1


def test_cache_nao_ignora_revogacao_na_requisicao_seguinte(client):
    from app import app
    # Mesmo com contexto da aplicação mantido, cada request exige validação.
    with app.app_context():
        assert client.get('/ferramentas').status_code == 200
        with client.session_transaction() as sess:
            token = sess['session_token']
        with closing(db.get_conn()) as conn:
            conn.execute('DELETE FROM user_sessions WHERE session_token=?', (token,))
            conn.commit()
        response = client.get('/ferramentas')
        assert response.status_code == 302
        assert '/login' in response.location


def test_busca_parcial_epi_nao_carrega_historico(client):
    with patch.object(epi, 'entregas', side_effect=AssertionError('histórico desnecessário')), \
         patch.object(epi, 'devolucoes', side_effect=AssertionError('devoluções desnecessárias')):
        response = client.get('/estoque/epis?filtro=luva', headers={'X-Stock-Fragment':'1'})
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'X-Stock-Fragment' in response.headers['Vary']


def test_devolucoes_respeita_lista_visivel_vazia(conn):
    with patch.object(epi, 'entregas', side_effect=AssertionError('consulta repetida')):
        assert epi.devolucoes(conn, entregas_visiveis=[]) == []


def test_diagnostico_suporta_python_sem_is_junction(tmp_path, monkeypatch):
    import sqlite3
    from pathlib import Path
    from services.conferencia_fotos import conferir
    monkeypatch.delattr(Path, 'is_junction', raising=False)
    banco = tmp_path / 'dados.db'
    with sqlite3.connect(banco) as conn:
        conn.execute('CREATE TABLE diario_fotos(id,diario_id,arquivo)')
        conn.execute('CREATE TABLE diario_eventos(id,antes_json,depois_json)')
        conn.execute('CREATE TABLE lixeira(id,tipo,snapshot_json)')
    pasta = tmp_path / 'uploads' / 'diarios'
    pasta.mkdir(parents=True)
    (pasta / 'foto-sem-vinculo.jpg').write_bytes(b'arquivo de teste')
    resultado = conferir(banco, tmp_path / 'uploads')
    assert resultado['referencias_completas'] is True
    assert resultado['arquivos_sem_vinculo_identificado'][0]['arquivo'] == 'foto-sem-vinculo.jpg'
    assert (pasta / 'foto-sem-vinculo.jpg').exists()
