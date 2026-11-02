"""Renomear categorias e reutilizar números sem reaproveitar identidades."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import json
import pytest
import database as db
from services.categorias_ferramentas import adicionar, salvar, remover
from services.familias_ferramentas import familia_exibida
from tests.forms import form_data


def categoria(conn, nome='Lavadora de teste'):
    adicionar(conn, nome)
    return conn.execute('SELECT id FROM categorias_ferramenta WHERE nome=?', (nome,)).fetchone()[0]


def renomear(conn, cid, novo):
    row = conn.execute('SELECT * FROM categorias_ferramenta WHERE id=?', (cid,)).fetchone()
    salvar(conn, cid, row['nome'], novo, novo, familia_exibida(row['nome'], row['familia']))


def registros(conn, table):
    return [tuple(row) for row in conn.execute('SELECT * FROM ' + table + ' ORDER BY id')]


def test_categoria_renomeada_mantem_ids_numeros_e_eventos(conn):
    cid = categoria(conn)
    f1 = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    f2 = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    mid = db.insert_movimentacao(conn, {'ferramenta_id': f2, 'destino': 'Obra'})
    db.concluir_movimentacao(conn, mid)
    manut = db.insert_manutencao(conn, {'ferramenta_id': f2})
    db.concluir_manutencao(conn, manut, {'descricao': 'Revisão', 'responsavel': 'Oficina', 'custo': '12,50'})
    db.delete_ferramenta(conn, f2)
    tabelas = ('movimentacoes', 'manutencoes', 'documentos_retirada', 'lixeira')
    antes = {t: registros(conn, t) for t in tabelas}
    versao = db.get_ferramenta(conn, f1)['versao']
    renomear(conn, cid, 'Lavadora Elétrica de teste')
    assert {t: registros(conn, t) for t in tabelas} == antes
    atual = db.get_ferramenta(conn, f1)
    assert (atual['id'], atual['numero_tipo'], atual['tipo']) == (f1, 1, 'Lavadora Elétrica de teste')
    assert atual['versao'] > versao
    f3 = db.insert_ferramenta(conn, {'tipo': atual['tipo']})
    assert f3 != f2 and db.get_ferramenta(conn, f3)['numero_tipo'] == 2
    assert db.get_ferramenta_historico(conn, f3) == []
    assert conn.execute('SELECT ferramenta_id FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == f2
    assert {t: registros(conn, t) for t in tabelas} == antes


def test_sequencia_usa_maior_numero_atual_independente_da_familia(conn):
    for nome in ('Teste Elétrica', 'Teste Combustão'):
        categoria(conn, nome)
        conn.execute('UPDATE categorias_ferramenta SET familia=? WHERE nome=?', ('Lavadoras', nome))
        conn.commit()
    a = db.insert_ferramenta(conn, {'tipo': 'Teste Elétrica'})
    b = db.insert_ferramenta(conn, {'tipo': 'Teste Elétrica'})
    c = db.insert_ferramenta(conn, {'tipo': 'Teste Elétrica'})
    db.delete_ferramenta(conn, b)
    assert db.get_ferramenta(conn, db.insert_ferramenta(conn, {'tipo': 'Teste Elétrica'}))['numero_tipo'] == 4
    assert db.get_ferramenta(conn, db.insert_ferramenta(conn, {'tipo': 'Teste Combustão'}))['numero_tipo'] == 1
    assert db.get_ferramenta(conn, a)['numero_tipo'] == 1
    assert db.get_ferramenta(conn, c)['numero_tipo'] == 3


def test_excluido_nao_reserva_numero_apos_reinicializar_schema(conn):
    categoria(conn)
    db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    fid = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    db.delete_ferramenta(conn, fid)
    conn.execute('UPDATE ferramentas_sequencias SET ultimo=90 WHERE tipo=?', ('Lavadora de teste',))
    conn.commit()
    db._ensure_columns(conn)
    novo = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    assert novo != fid and db.get_ferramenta(conn, novo)['numero_tipo'] == 2


def test_restauracao_resolve_nome_anterior_e_recusa_numero_ocupado(conn):
    cid = categoria(conn)
    fid = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()[0]
    snap = conn.execute('SELECT snapshot_json FROM lixeira WHERE id=?', (lid,)).fetchone()[0]
    renomear(conn, cid, 'Lavadora Renomeada')
    renomear(conn, cid, 'Lavadora Elétrica de teste')
    novo = db.insert_ferramenta(conn, {'tipo': 'Lavadora Elétrica de teste'})
    with pytest.raises(db.ValidationError, match='reutilizado'):
        db.restaurar_lixeira(conn, lid)
    assert conn.execute('SELECT snapshot_json FROM lixeira WHERE id=?', (lid,)).fetchone()[0] == snap
    db.delete_ferramenta(conn, novo)
    assert db.restaurar_lixeira(conn, lid) == ('ferramenta', fid)
    assert db.get_ferramenta(conn, fid)['label'] == 'Lavadora Elétrica de teste 1'
    assert json.loads(snap)['pai']['tipo'] == 'Lavadora de teste'


def test_reenvio_nao_cria_outra_ferramenta_apos_renomear(conn):
    cid = categoria(conn)
    dados = {'tipo': 'Lavadora de teste'}
    fid = db.insert_ferramenta(conn, dados, chave='cadastro-repetido')
    renomear(conn, cid, 'Lavadora Elétrica de teste')
    assert db.insert_ferramenta(conn, dados, chave='cadastro-repetido') == fid
    assert db.get_ferramenta(conn, fid)['numero_tipo'] == 1
    with pytest.raises(db.ValidationError, match='não está cadastrado'):
        db.insert_ferramenta(conn, dados, chave='cadastro-novo')


@pytest.mark.parametrize('nome', ['Outra categoria', 'OUTRA CATEGORIA', '  Outra   categoria  '])
def test_nao_mescla_categorias_ou_muda_familia_quando_ha_conflito(conn, nome):
    cid = categoria(conn)
    categoria(conn, 'Outra categoria')
    fid = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    antes = registros(conn, 'categorias_ferramenta')
    with pytest.raises(db.ValidationError, match='Já existe'):
        renomear(conn, cid, nome)
    assert registros(conn, 'categorias_ferramenta') == antes
    assert db.get_ferramenta(conn, fid)['tipo'] == 'Lavadora de teste'


def test_bloqueia_nome_anterior_de_outra_categoria(conn):
    cid = categoria(conn)
    renomear(conn, cid, 'Lavadora Elétrica de teste')
    with pytest.raises(db.ValidationError, match='histórico'):
        adicionar(conn, 'Lavadora de teste')
    with pytest.raises(db.ValidationError, match='nomes históricos'):
        remover(conn, 'Lavadora Elétrica de teste')


def test_edicao_antiga_ou_familia_desatualizada_nao_sobrescreve(conn):
    cid = categoria(conn)
    with pytest.raises(db.ValidationError, match='outra pessoa'):
        salvar(conn, cid, 'Lavadora de teste', 'Novo nome', 'Nova família', 'Família antiga')
    assert conn.execute('SELECT nome FROM categorias_ferramenta WHERE id=?', (cid,)).fetchone()[0] == 'Lavadora de teste'
    renomear(conn, cid, 'Lavadora Elétrica de teste')
    with pytest.raises(db.ValidationError, match='alterada ou removida'):
        salvar(conn, cid, 'Lavadora de teste', 'Outro nome', 'Família', 'Lavadora de teste')


def test_nome_atualizado_aparece_no_cadastro_e_post_cria_categoria_correta(client, csrf_token):
    conn = db.get_conn()
    cid = categoria(conn)
    conn.close()
    response = client.post('/ferramentas/categorias', data={'csrf_token': csrf_token, 'acao': 'categoria',
        'categoria_id': cid, 'nome': 'Lavadora de teste', 'novo_nome': 'Lavadora Elétrica de teste',
        'familia': 'Lavadoras', 'familia_anterior': 'Lavadora de teste'}, follow_redirects=True)
    assert response.status_code == 200
    assert 'Categoria atualizada nos cadastros.' in response.get_data(as_text=True)
    html = client.get('/ferramentas/nova').get_data(as_text=True)
    assert 'value="Lavadora Elétrica de teste"' in html and 'value="Lavadora de teste"' not in html
    dados = form_data(client, '/ferramentas/nova', {'tipo': 'Lavadora Elétrica de teste'})
    assert client.post('/ferramentas/nova', data=dados).status_code == 302
    conn = db.get_conn()
    assert conn.execute('SELECT numero_tipo FROM ferramentas WHERE tipo=?', ('Lavadora Elétrica de teste',)).fetchone()[0] == 1
    conn.close()


def test_usuario_sem_permissao_nao_renomeia(client_viewer):
    client, csrf = client_viewer
    conn = db.get_conn()
    cid = categoria(conn)
    conn.close()
    response = client.post('/ferramentas/categorias', data={'csrf_token': csrf, 'acao': 'categoria',
        'categoria_id': cid, 'nome': 'Lavadora de teste', 'novo_nome': 'Proibido',
        'familia': '', 'familia_anterior': 'Lavadora de teste'})
    assert response.status_code == 302
    conn = db.get_conn()
    assert conn.execute('SELECT nome FROM categorias_ferramenta WHERE id=?', (cid,)).fetchone()[0] == 'Lavadora de teste'
    conn.close()


def test_criacoes_concorrentes_reutilizam_apenas_um_numero(conn):
    categoria(conn)
    db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    fid = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    db.delete_ferramenta(conn, fid)
    barrier = Barrier(2)
    def criar():
        c = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.insert_ferramenta(c, {'tipo': 'Lavadora de teste'})
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: criar(), range(2)))
    assert len(set(ids)) == 2 and fid not in ids
    assert sorted(db.get_ferramenta(conn, i)['numero_tipo'] for i in ids) == [2, 3]


def test_remover_categoria_em_uso_e_recusado(conn):
    categoria(conn)
    db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    with pytest.raises(db.ValidationError, match='tem ferramentas'):
        remover(conn, 'Lavadora de teste')


def test_renomear_em_transacao_composta_reverte_tudo_em_erro(conn):
    from services.transacoes import transacao
    cid = categoria(conn)
    fid = db.insert_ferramenta(conn, {'tipo': 'Lavadora de teste'})
    antes = db.get_ferramenta(conn, fid)
    with pytest.raises(RuntimeError):
        with transacao(conn):
            salvar(conn, cid, 'Lavadora de teste', 'Outro nome', 'Outra família', 'Lavadora de teste', commit=False)
            raise RuntimeError('Falha após a mudança')
    assert db.get_ferramenta(conn, fid) == antes
    assert conn.execute('SELECT familia FROM categorias_ferramenta WHERE id=?', (cid,)).fetchone()[0] is None
    assert not conn.execute('SELECT 1 FROM categorias_ferramenta_aliases WHERE categoria_id=?', (cid,)).fetchone()
