import pytest
import database as db
from tests.test_movimentacoes_devolucao import saida


@pytest.mark.parametrize('status', [None,'','Legado'])
def test_status_desconhecido_nao_parece_devolvido(conn,status):
    _, mid = saida(conn)
    conn.execute('UPDATE movimentacoes SET status=? WHERE id=?',(status,mid))
    conn.commit()
    lote = db.get_lote(conn,'lote-teste')
    assert lote['a_conferir'] == 1
    assert lote['em_campo'] == lote['devolvidos'] == 0
    assert lote['status'] == 'A conferir'
    assert lote['itens'][0]['status_original'] == status
    assert 'lote-teste' not in [l['lote_id'] for l in db.get_lotes(conn, status='Concluída')]
    assert 'lote-teste' in [l['lote_id'] for l in db.get_lotes(conn,status='A conferir')]
    with pytest.raises(db.ValidationError,match='desconhecida'):
        db.devolver_lote(conn,'lote-teste',[mid])


def test_lote_misto_permanece_pendente_apos_devolucao_valida(conn):
    _, mid = saida(conn)
    _, incerto = saida(conn)
    conn.execute("UPDATE movimentacoes SET status='Legado' WHERE id=?",(incerto,))
    conn.commit()
    assert db.devolver_lote(conn,'lote-teste',[mid]) == (1,1)
    lote = db.get_lote(conn,'lote-teste')
    assert lote['devolvidos'] == 1 and lote['a_conferir'] == 1
    assert lote['status'] == 'A conferir'


def test_outra_retirada_incerta_nao_libera_ferramenta(conn):
    fid, mid = saida(conn)
    conn.execute("INSERT INTO movimentacoes(ferramenta_id,origem,destino,status,data) VALUES (?,'Depósito','Obra antiga','Legado','2026-01-01')", (fid,))
    conn.commit()
    assert db.concluir_movimentacao(conn, mid)
    assert db.get_ferramenta(conn,fid)['status'] == 'Em Uso'


@pytest.mark.parametrize('situacao', [None, '', 'Legado'])
def test_correcao_nao_libera_ferramenta_com_outra_retirada_incerta(conn, situacao):
    fid, mid = saida(conn)
    outra = conn.execute("INSERT INTO movimentacoes(ferramenta_id,origem,destino,status,data) VALUES (?,'Depósito','Obra antiga',?,'2026-01-01')", (fid,situacao)).lastrowid
    conn.commit()
    db.editar_lote(conn, 'lote-teste', corrigir=[mid], quem='Conferente',
                   justificativa='Retirada lançada por engano na conferência')
    assert db.get_ferramenta(conn,fid)['status'] == 'Em Uso'
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(outra,)).fetchone()[0] == situacao
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(mid,)).fetchone()[0] == 'Corrigida'


def test_telas_mostram_incerteza_sem_botao_de_baixa(client):
    conn = db.get_conn()
    try:
        _, mid = saida(conn)
        conn.execute("UPDATE movimentacoes SET status='Legado' WHERE id=?",(mid,))
        conn.commit()
    finally:
        conn.close()
    html = client.get('/movimentacoes?status=A+conferir&filtro=Retorno').get_data(as_text=True)
    assert 'A conferir: Legado' in html
    resposta = client.get('/movimentacoes/devolver/lote-teste')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'Situação registrada: Legado' in html
    assert 'já devolvida' not in html
    assert 'Confirmar Devolução' not in html
