import database as db


def test_leitor_nao_recebe_atalhos_de_escrita_e_consulta_grafico(client_viewer):
    tc, _ = client_viewer
    html = tc.get('/').get_data(as_text=True)
    for url in ('/movimentacoes/nova','/ferramentas/nova','/obras/nova',
                '/funcionarios/novo','/estoque/novo','/cadastros/kits/novo','/obras'):
        assert f'href="{url}"' not in html
    assert 'id="dashboard-months"' in html
    assert tc.get('/api/dashboard/movs-por-mes').status_code == 200
    assert 'Ações Rápidas' not in html
    assert 'href="/movimentacoes"' in html


def test_status_desconhecido_nao_conta_como_disponivel(client):
    conn = db.get_conn()
    try:
        antes = db.get_dashboard_stats(conn)
        conn.execute("INSERT INTO ferramentas(tipo,status) VALUES ('Fictícia','Não devolvida')")
        conn.commit()
        depois = db.get_dashboard_stats(conn)
    finally:
        conn.close()
    assert depois['ferramentas_disponiveis'] == antes['ferramentas_disponiveis']
    assert depois['total_ferramentas'] == antes['total_ferramentas'] + 1
    html = client.get('/').get_data(as_text=True)
    assert f'data-metric="disponiveis">{depois["ferramentas_disponiveis"]}</strong>' in html
    assert 'Outros / a conferir' in html
    assert '/movimentacoes/concluir/' not in html
    assert 'Indicadores detalhados' in html
    assert 'chart.umd' not in html  # O gráfico agora é renderizado no servidor.
