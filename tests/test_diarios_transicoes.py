import json
import sqlite3
import pytest
import database as db
from tests.test_diario import _obra,_func,_diario_completo


def preparar(conn):
    return _diario_completo(conn,_obra(conn),_func(conn))


def test_fluxo_registra_autor_conteudo_e_reenvio(conn):
    did=preparar(conn)
    versao=db.get_diario(conn,did)['versao']
    for _ in range(2):
        db.enviar_diario(conn,did,quem='Encarregado',versao=versao,chave='envio')
    enviado=db.get_diario(conn,did)
    db.aprovar_diario(conn,did,'Revisor','Conferido',versao=enviado['versao'],chave='aprovacao')
    rows=conn.execute('SELECT * FROM diario_eventos WHERE diario_id=? ORDER BY id',(did,)).fetchall()
    assert [r['acao'] for r in rows]==['Enviar','Aprovar']
    assert [r['usuario'] for r in rows]==['Encarregado','Revisor']
    assert json.loads(rows[1]['antes_json'])['servicos']==enviado['servicos']
    assert json.loads(rows[1]['depois_json'])['status']=='Aprovado'
    assert rows[1]['observacao']=='Conferido'


def test_revisao_antiga_nao_aprova_novo_envio(conn):
    did=preparar(conn)
    db.enviar_diario(conn,did)
    antigo=db.get_diario(conn,did)['versao']
    db.pedir_correcao_diario(conn,did,'Revisor','Corrigir serviço')
    db.enviar_diario(conn,did)
    with pytest.raises(db.ValidationError,match='alterado'):
        db.aprovar_diario(conn,did,'Revisor',versao=antigo)
    assert db.get_diario(conn,did)['status']=='Enviado'


def test_falha_no_evento_desfaz_aprovacao(conn):
    did=preparar(conn)
    db.enviar_diario(conn,did)
    before=db.get_diario(conn,did)
    conn.execute("CREATE TEMP TRIGGER impedir_evento BEFORE INSERT ON diario_eventos BEGIN SELECT RAISE(ABORT,'falha'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.aprovar_diario(conn,did,'Revisor',chave='falha-aprovacao')
    assert db.get_diario(conn,did)==before
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='falha-aprovacao'").fetchone()


def test_correcao_exige_motivo_e_reenvio_antigo_nao_reabre(conn):
    did=preparar(conn)
    db.enviar_diario(conn,did)
    with pytest.raises(db.ValidationError,match='motivo'):
        db.pedir_correcao_diario(conn,did,'Revisor',' ')
    versao=db.get_diario(conn,did)['versao']
    db.pedir_correcao_diario(conn,did,'Revisor','Conferir descrição',versao=versao,chave='correcao')
    db.enviar_diario(conn,did)
    db.pedir_correcao_diario(conn,did,'Revisor','Conferir descrição',versao=versao,chave='correcao')
    assert db.get_diario(conn,did)['status']=='Enviado'
