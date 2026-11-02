import database as db
from tests.forms import form_data
from tests.test_diario import _obra,_func,_diario_completo


def test_duplicacao_nao_confirma_seguranca_do_dia_anterior(conn):
    did=_diario_completo(conn,_obra(conn),_func(conn))
    conn.execute("UPDATE diarios SET hora_inicio='08:00',hora_fim='17:00',clima='Chuvoso',houve_incidente=1 WHERE id=?",(did,))
    conn.commit()
    novo=db.duplicar_diario(conn,did,'Conferente',chave='duplicar')
    assert db.duplicar_diario(conn,did,'Conferente',chave='duplicar')==novo
    diario=db.get_diario(conn,novo)
    assert diario['dds'] is None and diario['epis'] is None
    assert not diario['sem_pendencias'] and not diario['houve_incidente']
    assert not diario['clima'] and not diario['hora_inicio'] and not diario['hora_fim']
    assert diario['servicos'] and diario['efetivo'] and diario['materiais']
    assert not diario['fotos'] and not diario['pendencias']
    assert conn.execute("SELECT COUNT(*) FROM diario_eventos WHERE diario_id=? AND acao='Duplicação'",(novo,)).fetchone()[0]==1
    assert any('DDS' in f for f in db.validar_envio_diario(conn,novo))


def test_http_duplicacao_confere_versao_e_reenvio(client):
    conn=db.get_conn()
    try:
        did=_diario_completo(conn,_obra(conn),_func(conn))
        url=f'/diarios/{did}/duplicar'
        dados=form_data(client,url)
        conn.execute("UPDATE diarios SET resumo='Texto mais recente' WHERE id=?",(did,))
        conn.commit()
        assert 'alterado' in client.post(url,data=dados).get_data(as_text=True)
        dados=form_data(client,url)
        primeira=client.post(url,data=dados)
        segunda=client.post(url,data=dados)
        assert primeira.status_code==segunda.status_code==302
        assert primeira.location==segunda.location
        assert conn.execute("SELECT COUNT(*) FROM diario_eventos WHERE acao='Duplicação'").fetchone()[0]==1
    finally:
        conn.close()
