import sqlite3
import pytest
import database as db
from tests.forms import form_data


@pytest.mark.parametrize('operacao', ['listar','criar','editar'])
def test_falha_inesperada_fecha_conexao(client, monkeypatch, operacao):
    import routes.funcionarios as rotas
    conn = db.get_conn()
    fid = db.insert_funcionario(conn, {'nome':'Pessoa fictícia'})
    url = '/funcionarios/novo' if operacao == 'criar' else f'/funcionarios/editar/{fid}'
    dados = form_data(client,url,{'nome':'Pessoa atualizada'}) if operacao != 'listar' else None
    monkeypatch.setattr(rotas, '_conn', lambda: conn)
    def falha(*a, **k):
        raise RuntimeError('Falha simulada na rota')
    monkeypatch.setattr(db, {'listar':'get_funcionarios','criar':'insert_funcionario','editar':'update_funcionario'}[operacao], falha)
    try:
        if operacao == 'listar':
            client.get('/funcionarios')
        else:
            client.post(url,data=dados)
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            conn.execute('SELECT 1')
    finally:
        conn.close()
