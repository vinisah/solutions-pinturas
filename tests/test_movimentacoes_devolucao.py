from tests.forms import post_form
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import database as db


def saida(conn, lote='lote-teste'):
    db.insert_categoria_ferramenta(conn, 'Retorno seguro')
    fid = db.insert_ferramenta(conn, {'tipo': 'Retorno seguro'})
    mid = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'origem': 'Depósito',
                                      'destino': 'Obra', 'lote_id': lote})
    return fid, mid


def test_devolucoes_simultaneas_registram_um_evento(conn):
    fid, mid = saida(conn)
    barrier = Barrier(2)
    def devolver():
        connection = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.concluir_movimentacao(connection, mid, quem='Conferente')
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: devolver(), range(2))) == [False, True]
    mov = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()
    assert mov['devolvido_por'] == 'Conferente'
    assert mov['devolvido_em']
    assert conn.execute('SELECT COUNT(*) FROM movimentacao_eventos WHERE movimentacao_id=?', (mid,)).fetchone()[0] == 1
    assert db.get_ferramenta(conn, fid)['status'] == 'Disponível'


def test_ids_repetidos_nao_inflam_contagem_e_reenvio_nao_libera_nova_saida(conn):
    fid, mid = saida(conn)
    _, outro = saida(conn)
    assert db.devolver_lote(conn, 'lote-teste', [mid, mid], quem='Conferente') == (1, 1)
    nova = db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Outra obra', 'lote_id': 'outro-lote'})
    assert db.devolver_lote(conn, 'lote-teste', [mid], quem='Outro') == (0, 1)
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (nova,)).fetchone()[0] == 'Ativa'


def test_id_de_outro_lote_recusa_toda_devolucao(conn):
    fid, mid = saida(conn)
    _, estranho = saida(conn, 'outro')
    with pytest.raises(db.ValidationError, match='não pertence'):
        db.devolver_lote(conn, 'lote-teste', [mid, estranho])
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    assert not conn.execute('SELECT 1 FROM movimentacao_eventos WHERE movimentacao_id=?', (mid,)).fetchone()


def test_outra_saida_legada_ativa_impede_liberar_ferramenta(conn):
    fid, mid = saida(conn)
    conn.execute("INSERT INTO movimentacoes(ferramenta_id,origem,destino,data,status) VALUES (?,'Depósito','Outra obra','','Ativa')", (fid,))
    conn.commit()
    assert db.concluir_movimentacao(conn, mid)
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'


def test_falha_no_evento_desfaz_devolucao_e_ferramenta(conn):
    fid, mid = saida(conn)
    conn.execute("CREATE TRIGGER falha_evento BEFORE INSERT ON movimentacao_eventos BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    conn.commit()
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError, match='falha simulada'):
        db.concluir_movimentacao(conn, mid)
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == 'Ativa'


def test_tela_exige_conferencia_e_preserva_marcacao_no_erro(client, csrf_token):
    from html.parser import HTMLParser
    conn = db.get_conn()
    _, mid = saida(conn)
    conn.close()
    url = '/movimentacoes/devolver/lote-teste'
    class Checks(HTMLParser):
        def __init__(self):
            super().__init__()
            self.marcados = []
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'input' and attrs.get('name') == 'voltou' and 'checked' in attrs:
                self.marcados.append(attrs['value'])
    pagina = Checks()
    pagina.feed(client.get(url).get_data(as_text=True))
    assert pagina.marcados == []
    response = post_form(client, url, data={'csrf_token': csrf_token, 'voltou': [str(mid), 'inválido']})
    assert response.status_code == 200
    pagina = Checks()
    pagina.feed(response.get_data(as_text=True))
    assert pagina.marcados == [str(mid)]
