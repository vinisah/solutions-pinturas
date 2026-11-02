import pytest
import database as db
from services.estatisticas import movimentacoes_mensais


def preparar(conn):
    conn.execute('DELETE FROM movimentacao_eventos')
    conn.execute('DELETE FROM movimentacoes')
    conn.executemany("INSERT INTO movimentacoes(data,devolvido_em,status,origem,destino) VALUES (?,?,?,'Depósito','Obra fictícia')", [
        ('2025-12-20', '2026-01-03T10:00:00', 'Concluída'),
        ('2026-01-10', '2026-02-03T10:00:00', 'Concluída'),
        ('2026-02-10', '2026-03-01T01:30:00Z', 'Concluída'),
        ('2026-03-10', None, 'Concluída'),
        ('2026-04-10', 'inválido', 'Concluída'),
        ('2026-05-10', '2026-06-10T10:00:00', 'Corrigida'),
        ('18/09/2026', None, 'Ativa'),
    ])
    conn.commit()


def test_retorno_conta_no_mes_efetivo_com_fuso(conn):
    preparar(conn)
    meses, sem_data = movimentacoes_mensais(conn, 2026)
    assert len(meses) == 12
    assert [m['saidas'] for m in meses] == [1,1,1,1,0,0,0,0,1,0,0,0]
    assert [m['retornos'] for m in meses] == [1,2,0,0,0,0,0,0,0,0,0,0]
    assert sem_data == 2
    assert db.get_movimentacoes_por_mes(conn, 2026) == meses


def test_api_conserva_lista_e_informa_sem_data(client):
    conn = db.get_conn()
    try:
        preparar(conn)
    finally:
        conn.close()
    resposta = client.get('/api/dashboard/movs-por-mes?year=2026')
    assert resposta.status_code == 200
    assert resposta.json[1] == {'mes':2, 'saidas':1, 'retornos':2}
    assert resposta.headers['X-Retornos-Sem-Data'] == '2'
    html = client.get('/').get_data(as_text=True)
    assert 'data efetiva da devolução' in html
    assert 'não têm data confiável' in html


@pytest.mark.parametrize('ano', ['0','10000','abc','2026.5','-1','٢٠٢٦'])
def test_ano_invalido_nao_finge_ano_atual(client, ano):
    resposta = client.get('/api/dashboard/movs-por-mes', query_string={'year':ano})
    assert resposta.status_code == 400
    assert resposta.is_json
