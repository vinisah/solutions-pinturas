import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import database as db
from tests.test_editar_lote import _fer, _seed_lote


@pytest.mark.parametrize('selecao', [['abc'], ['9223372036854775808'], ['-1']])
def test_id_invalido_recusa_toda_edicao(conn, selecao):
    f1, f2 = _fer(conn, 401), _fer(conn, 402)
    conn.commit()
    lote, _ = _seed_lote(conn, [f1])
    with pytest.raises(db.ValidationError):
        db.editar_lote(conn, lote, adicionar=[str(f2), *selecao], justificativa='Conferencia do lote no teste')
    assert db.get_ferramenta(conn, f2)['status'] == 'Disponível'


def test_correcao_de_outro_lote_recusa_inclusao_junto(conn):
    f1, f2, f3 = [_fer(conn, n) for n in (411, 412, 413)]
    conn.commit()
    lote, _ = _seed_lote(conn, [f1])
    _, outros = _seed_lote(conn, [f2])
    with pytest.raises(db.ValidationError, match='não pertence'):
        db.editar_lote(conn, lote, adicionar=[f3], corrigir=[outros[f2]], justificativa='Conferencia do lote no teste')
    assert db.get_ferramenta(conn, f3)['status'] == 'Disponível'
    assert db.get_ferramenta(conn, f2)['status'] == 'Em Uso'


def test_falha_no_evento_desfaz_correcao(conn):
    f1 = _fer(conn, 421)
    conn.commit()
    lote, mids = _seed_lote(conn, [f1])
    conn.execute("""CREATE TEMP TRIGGER falha_evento_edicao BEFORE INSERT ON movimentacao_eventos
        BEGIN SELECT RAISE(ABORT, 'falha simulada'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        db.editar_lote(conn, lote, corrigir=[mids[f1]], quem='Conferente', justificativa='Conferencia do lote no teste')
    assert db.get_ferramenta(conn, f1)['status'] == 'Em Uso'
    assert db.get_lote(conn, lote)['em_campo'] == 1


def test_correcao_concorrente_tem_um_unico_evento(conn):
    f1, f2 = _fer(conn, 431), _fer(conn, 432)
    conn.commit()
    lote, mids = _seed_lote(conn, [f1, f2])
    barreira = Barrier(2)
    def corrigir():
        connection = db.get_conn()
        try:
            barreira.wait(timeout=10)
            try:
                return db.editar_lote(connection, lote, corrigir=[mids[f2]], quem='Conferente', justificativa='Conferencia do lote no teste')
            except db.ValidationError:
                return 'revisar'
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: corrigir(), range(2)))
    assert resultados.count((0, 1)) == 1
    assert resultados.count('revisar') == 1
    eventos = conn.execute("SELECT * FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Correção'", (mids[f2],)).fetchall()
    assert len(eventos) == 1
    assert eventos[0]['usuario'] == 'Conferente'


def test_correcao_nao_libera_outra_saida_ativa_legada(conn):
    f1 = _fer(conn, 441)
    conn.commit()
    lote, mids = _seed_lote(conn, [f1])
    conn.execute("INSERT INTO movimentacoes (ferramenta_id,origem,destino,data,status,lote_id) VALUES (?,'Depósito','Outra obra','2026-07-18','Ativa','conflito-legado')", (f1,))
    conn.commit()
    db.editar_lote(conn, lote, corrigir=[mids[f1]], justificativa='Conferencia do lote no teste')
    assert db.get_ferramenta(conn, f1)['status'] == 'Em Uso'


def test_numero_exibido_do_lote_permanece_apos_inclusao_e_correcao(conn):
    f1, f2, f3 = [_fer(conn, n) for n in (451, 452, 453)]
    conn.commit()
    lote, mids = _seed_lote(conn, [f1, f2])
    numero = db.get_lote(conn, lote)['id_exibicao']
    assert numero == mids[f1]
    db.editar_lote(conn, lote, adicionar=[f3], corrigir=[mids[f1]],
                   justificativa='Substituição do item incluído por engano')
    assert db.get_lote(conn, lote)['id_exibicao'] == numero
    listado = next(l for l in db.get_lotes(conn, limit=None) if l['lote_id'] == lote)
    assert listado['id_exibicao'] == numero
    assert mids[f1] not in listado['mov_ids']
