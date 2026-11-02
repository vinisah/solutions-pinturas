import pytest
import database as db
from services.funcionarios import recuperar_desligado, consultar_recuperacoes
from tests.test_funcionarios_recuperacao import desligar


def test_historico_exibe_motivo_literal_e_nome_atual(client):
    conn = db.get_conn()
    try:
        fid = desligar(conn)
        recuperar_desligado(conn,fid,'Conferência <script>alert(1)</script>','Administrador')
        db.update_funcionario(conn,fid,{'nome':'Nome atualizado'})
        html = client.get('/funcionarios/recuperacoes').get_data(as_text=True)
        assert 'Nome no cadastro atual: Nome atualizado' in html
        assert 'Administrador' in html and f'Funcionário #{fid}' in html
        assert '&lt;script&gt;' in html and '<script>alert(1)</script>' not in html
    finally:
        conn.close()


def test_paginacao_independe_de_cadastro_existente(conn):
    conn.executemany('''INSERT INTO funcionario_recuperacoes
        (funcionario_id,usuario,motivo,criado_em,excluido_em_anterior,versao_anterior)
        VALUES (999999,'Admin',?,'2026-09-18T10:00:00-03:00','2026-09-17',1)''',
        [(f'Motivo {n}',) for n in range(51)])
    conn.commit()
    itens,mais = consultar_recuperacoes(conn)
    assert mais and len(itens)==50 and itens[0]['nome_atual'] is None
    outros,mais = consultar_recuperacoes(conn,itens[-1]['id'])
    assert not mais and len(outros)==1
    assert not {r['id'] for r in itens} & {r['id'] for r in outros}
    with pytest.raises(db.ValidationError):
        consultar_recuperacoes(conn,'inválido')


def test_usuario_comum_nao_acessa_historico(client_user):
    client,_,_ = client_user
    resposta = client.get('/funcionarios/recuperacoes')
    assert resposta.status_code==302 and resposta.location.endswith('/')
