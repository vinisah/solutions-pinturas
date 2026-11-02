import re
import pytest
import database as db


def preencher(conn):
    conn.execute('DELETE FROM documento_retirada_revisoes')
    conn.execute('DELETE FROM documentos_retirada')
    conn.executemany('''INSERT INTO documentos_retirada
        (numero,movimentacao_id,timestamp,data) VALUES (?,?,?,?)''',
        [(f'PAG-{n:03}', n, '2026-09-18T12:00:00', '2026-09-18')
         for n in range(1, 206)])
    conn.commit()


def test_todos_acessiveis_sem_duplicacao_e_insercao_nao_desloca_cursor(conn):
    preencher(conn)
    pagina = db.get_documentos_retirada(conn, limit=50)
    encontrados = [d['numero'] for d in pagina]
    conn.execute("INSERT INTO documentos_retirada(numero) VALUES ('NOVO')")
    conn.commit()
    while pagina:
        pagina = db.get_documentos_retirada(conn, limit=50, antes=pagina[-1]['id'])
        encontrados.extend(d['numero'] for d in pagina)
    assert encontrados == [f'PAG-{n:03}' for n in range(205, 0, -1)]
    assert len(db.get_documentos_retirada(conn, limit=None)) == 206


def test_navegacao_http_alcanca_documentos_anteriores_a_200(client):
    conn = db.get_conn()
    try:
        preencher(conn)
    finally:
        conn.close()
    url = '/documentos'
    vistos = []
    for pagina in range(5):
        resposta = client.get(url)
        assert resposta.status_code == 200
        html = resposta.get_data(as_text=True)
        numeros = re.findall(r'<span class="code">(PAG-\d+)</span>', html)
        assert len(numeros) == (50 if pagina < 4 else 5)
        vistos.extend(numeros)
        assert '18/09/2026' in html
        proxima = re.search(r'href="([^"]+)">Próximos documentos', html)
        if pagina < 4:
            assert proxima
            url = proxima.group(1)
        else:
            assert not proxima
            assert 'Mais recentes' in html
    assert len(set(vistos)) == 205
    assert vistos[-1] == 'PAG-001'


@pytest.mark.parametrize('cursor', ['0', '-1', 'abc', '1.5', '9223372036854775808', '١'])
def test_cursor_invalido_retorna_inicio(client, cursor):
    resposta = client.get('/documentos', query_string={'antes': cursor})
    assert resposta.status_code == 302
    assert resposta.location.endswith('/documentos')


def test_movimentacoes_exibe_vinculo_de_documento_antigo(client):
    conn = db.get_conn()
    try:
        preencher(conn)
        conn.execute('DELETE FROM movimentacoes')
        conn.execute("INSERT INTO movimentacoes(id,ferramenta_desc,origem,destino,data,status) VALUES (1,'Ferramenta do comprovante antigo','Depósito','Obra','2026-09-18','Ativa')")
        conn.commit()
    finally:
        conn.close()
    # Comprovantes continuam vinculados à retirada original, inclusive legados
    # sem cadastro de ferramenta que não podem compor o inventário por local.
    resposta = client.get('/movimentacoes?visao=retiradas')
    assert resposta.status_code == 200
    assert 'href="/documento/retirada/1"' in resposta.get_data(as_text=True)
