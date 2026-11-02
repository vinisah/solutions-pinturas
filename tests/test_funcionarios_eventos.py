import json
import sqlite3
import pytest
import database as db
from services.funcionarios import consultar_eventos


def eventos(conn, fid):
    return conn.execute('SELECT * FROM funcionario_eventos WHERE funcionario_id=? ORDER BY id', (fid,)).fetchall()


def test_ciclo_preserva_autoria_valores_e_reenvio(conn):
    fid = db.insert_funcionario(conn, {'nome':'Pessoa fictícia','data_admissao':'18/09/2026'}, chave='cad-evento', quem='Criador')
    assert db.insert_funcionario(conn, {'nome':'Pessoa fictícia','data_admissao':'18/09/2026'}, chave='cad-evento', quem='Criador') == fid
    db.update_funcionario(conn, fid, {'nome':'Nome corrigido'}, quem='Editor')
    db.delete_funcionario(conn, fid, 'Administrador', chave='exc-evento')
    db.delete_funcionario(conn, fid, 'Administrador', chave='exc-evento')
    lix = next(r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid)
    db.restaurar_lixeira(conn,lix['id'],quem='Restaurador')
    rows = eventos(conn,fid)
    assert [r['acao'] for r in rows] == ['Cadastro','Edição','Exclusão','Restauração da lixeira']
    assert [r['usuario'] for r in rows] == ['Criador','Editor','Administrador','Restaurador']
    assert json.loads(rows[1]['antes_json'])['nome'] == 'Pessoa fictícia'
    assert json.loads(rows[1]['depois_json'])['nome'] == 'Nome corrigido'
    assert rows[2]['depois_json'] is None
    assert json.loads(rows[3]['depois_json'])['id'] == fid


@pytest.mark.parametrize('acao', ['criar','editar','excluir'])
def test_falha_no_historico_desfaz_operacao(conn, acao):
    fid = db.insert_funcionario(conn, {'nome':'Cadastro preservado'})
    antes = db.get_funcionario(conn,fid)
    total = conn.execute('SELECT COUNT(*) FROM funcionarios').fetchone()[0]
    conn.execute("CREATE TRIGGER falha_evento BEFORE INSERT ON funcionario_eventos BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        if acao == 'criar':
            db.insert_funcionario(conn, {'nome':'Novo'}, chave='evento-falha')
        elif acao == 'editar':
            db.update_funcionario(conn, fid, {'nome':'Não salvar'})
        else:
            db.delete_funcionario(conn, fid, chave='evento-falha')
    assert db.get_funcionario(conn,fid) == antes
    assert conn.execute('SELECT COUNT(*) FROM funcionarios').fetchone()[0] == total
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='evento-falha'").fetchone()
    assert not any(r['ref_id']==fid for r in db.get_lixeira(conn,tipo='funcionario'))


def test_paginacao_sem_perder_eventos(conn):
    fid = db.insert_funcionario(conn, {'nome':'Pessoa'})
    for n in range(54):
        db.update_funcionario(conn,fid,{'nome':f'Pessoa {n}'})
    primeira, mais = consultar_eventos(conn)
    segunda, _ = consultar_eventos(conn, primeira[-1]['id'])
    assert len(primeira)==50 and mais
    ids = [i['id'] for i in primeira+segunda]
    assert len(ids)==len(set(ids))
    assert len([i for i in primeira+segunda if i['funcionario_id']==fid]) == 55


def test_historico_http_protegido_e_data_brasileira(client, client_viewer):
    tc, _ = client_viewer
    conn = db.get_conn()
    try:
        db.insert_funcionario(conn, {'nome':'<script>fictício</script>', 'data_admissao':'18/09/2026'}, quem='Autor fictício')
    finally:
        conn.close()
    assert tc.get('/funcionarios/historico').status_code == 302
    resposta = client.get('/funcionarios/historico')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert '&lt;script&gt;fictício&lt;/script&gt;' in html
    assert '18/09/2026' in html and 'Autor fictício' in html
    assert client.get('/funcionarios/historico?antes=erro').status_code == 302


@pytest.mark.parametrize('modo', ['retido','lixeira'])
def test_recuperacao_falha_sem_historico_nao_altera_origem(conn, modo):
    from tests.test_funcionarios_recuperacao import desligar
    from services.funcionarios import recuperar_desligado
    if modo == 'retido':
        fid = desligar(conn)
        antes = db.get_funcionario_retido(conn,fid)
    else:
        fid = db.insert_funcionario(conn, {'nome':'Pessoa arquivada'})
        db.delete_funcionario(conn,fid)
        lix = next(r for r in db.get_lixeira(conn,tipo='funcionario') if r['ref_id']==fid)
    conn.execute("CREATE TRIGGER falha_recuperar_evento BEFORE INSERT ON funcionario_eventos BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        if modo == 'retido':
            recuperar_desligado(conn,fid,'Conferência','Administrador',chave='rec-evento-falha')
        else:
            db.restaurar_lixeira(conn,lix['id'],quem='Administrador')
    assert not db.get_funcionario(conn,fid)
    if modo == 'retido':
        assert db.get_funcionario_retido(conn,fid) == antes
        assert not conn.execute('SELECT 1 FROM funcionario_recuperacoes WHERE funcionario_id=?',(fid,)).fetchone()
    else:
        assert any(r['id']==lix['id'] for r in db.get_lixeira(conn,tipo='funcionario'))
