"""Agrupamento visual preserva retiradas, estados, busca e permissões."""
import copy
import sqlite3
from contextlib import contextmanager, closing
from html.parser import HTMLParser

import pytest
import database as db
from exceptions import ValidationError
from services.consulta_movimentacoes import listar
from services.familias_ferramentas import agrupar_lotes, salvar, familia_exibida, ensure_schema


@contextmanager
def conexao():
    with closing(db.get_conn()) as conn:
        with conn:
            yield conn


def registrar(conn, descricao, status='Ativa', lote='lote-teste', pendente=0):
    return conn.execute('''INSERT INTO movimentacoes
        (ferramenta_desc,status,lote_id,nao_devolvida,origem,destino,data)
        VALUES (?,?,?,?,'Depósito','Obra de teste','2026-10-02')''',
        (descricao, status, lote, pendente)).lastrowid


def test_agrupa_sem_mudar_contagens_registros_ou_separacao_das_retiradas(conn):
    conn.execute('DELETE FROM movimentacoes')
    registrar(conn, 'Lixadeira de Piso 10')
    registrar(conn, 'Lixadeira de Piso 2', pendente=1)
    registrar(conn, 'Lixadeira de Teto 1', 'Concluída')
    registrar(conn, 'Lixadeira de Parede 3', None)
    registrar(conn, 'Furadeira 1')
    registrar(conn, 'Lixadeira de Piso 9', 'Corrigida')
    registrar(conn, 'Lixadeira de Piso 1', lote='outro-lote')
    antes = db.get_lotes(conn, limit=None)
    intactos = copy.deepcopy(antes)
    dados = [tuple(r) for r in conn.execute('SELECT * FROM movimentacoes ORDER BY id')]
    agrupar_lotes(conn, antes)
    assert [{k:v for k,v in lote.items() if k!='grupos_ferramentas'} for lote in antes] == intactos
    assert [tuple(r) for r in conn.execute('SELECT * FROM movimentacoes ORDER BY id')] == dados
    lote = next(l for l in antes if l['lote_id']=='lote-teste')
    grupo = next(g for g in lote['grupos_ferramentas'] if g['nome']=='Lixadeiras')
    assert (grupo['total'],grupo['em_campo'],grupo['devolvidos'],grupo['a_conferir'],grupo['pendencias']) == (4,2,1,1,1)
    pisos = [i['ferramenta_desc'] for i in grupo['itens'] if 'de Piso' in i['ferramenta_desc']]
    assert pisos == ['Lixadeira de Piso 2','Lixadeira de Piso 10']
    assert sum(g['total'] for g in lote['grupos_ferramentas']) == lote['total'] == 5


def test_categoria_personalizada_vazio_e_grafia_de_familia(conn):
    tipo = 'Ferramenta de precisão 220V'
    db.insert_categoria_ferramenta(conn, tipo)
    salvar(conn, tipo, '  lixadeiras  ', tipo)
    assert conn.execute('SELECT familia FROM categorias_ferramenta WHERE nome=?',(tipo,)).fetchone()[0] == 'Lixadeiras'
    conn.execute('DELETE FROM movimentacoes')
    registrar(conn, tipo+' 12')
    grupos = listar(conn, 'Ativa')[0][0]['grupos_ferramentas']
    assert grupos[0]['nome']=='Lixadeiras' and grupos[0]['itens'][0]['ferramenta_desc']==tipo+' 12'
    salvar(conn, tipo, '', 'Lixadeiras')
    assert listar(conn, 'Ativa')[0][0]['grupos_ferramentas'][0]['nome']==tipo
    assert familia_exibida('Lixadeira de Piso', '') == 'Lixadeira de Piso'


def test_historico_e_tipo_novo_nao_sao_reclassificados_por_semelhanca(conn):
    conn.execute('DELETE FROM movimentacoes')
    registrar(conn,'Lixadeira experimental 12')
    registrar(conn,'Compressor 220V 1')
    registrar(conn,'Sem identificação',None)
    lotes = listar(conn,'Ativa')[0]
    assert {g['nome'] for g in lotes[0]['grupos_ferramentas']} == {'Lixadeira experimental','Compressor 220V'}
    assert len(lotes[0]['itens']) == 3


def test_migracao_e_idempotente_e_preserva_categoria():
    conn = sqlite3.connect(':memory:'); conn.row_factory=sqlite3.Row
    try:
        conn.execute('CREATE TABLE categorias_ferramenta(id INTEGER PRIMARY KEY,nome TEXT UNIQUE)')
        conn.execute("INSERT INTO categorias_ferramenta VALUES (17,'Tipo legado')")
        ensure_schema(conn,db._add_column_if_missing)
        salvar(conn,'Tipo legado','Família escolhida','Tipo legado')
        ensure_schema(conn,db._add_column_if_missing)
        assert tuple(conn.execute('SELECT * FROM categorias_ferramenta').fetchone()) == (17,'Tipo legado','Família escolhida')
    finally: conn.close()


@pytest.mark.parametrize('familia,esperada',[('Nova família','desatualizada'),('x'*101,'Lixadeiras')])
def test_familia_invalida_ou_formulario_antigo_nao_sobrescreve(conn,familia,esperada):
    antes=conn.execute("SELECT familia FROM categorias_ferramenta WHERE nome='Lixadeira de Piso'").fetchone()[0]
    with pytest.raises(ValidationError): salvar(conn,'Lixadeira de Piso',familia,esperada)
    assert conn.execute("SELECT familia FROM categorias_ferramenta WHERE nome='Lixadeira de Piso'").fetchone()[0] == antes


class GruposHTML(HTMLParser):
    def __init__(self):
        super().__init__(); self.grupos=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='details' and attrs.get('class')=='mov-group': self.grupos.append(attrs)


def test_busca_abre_grupo_correto_e_pendencia_fica_no_resumo(client):
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        registrar(conn,'Furadeira 1')
        registrar(conn,'Lixadeira de Piso 2',pendente=1)
        registrar(conn,'Lixadeira de Teto 1','Concluída')
    html=client.get('/movimentacoes?filtro=lixadeira%202&visao=retiradas').get_data(as_text=True)
    parser=GruposHTML(); parser.feed(html)
    assert len(parser.grupos)==2 and sum('open' in g for g in parser.grupos)==1
    assert 'mov-tool-match' in html and '1 não devolvida' in html
    assert '>2 em campo</span>' in html and '2/3 em campo' not in html
    assert 'Lixadeira de Teto 1' not in html and 'data-mov-pending>' in html
    sem_busca=client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    parser=GruposHTML(); parser.feed(sem_busca)
    assert all('open' not in g for g in parser.grupos)


def test_familia_pode_ser_salva_pelo_formulario_com_csrf(client,csrf_token):
    response=client.post('/ferramentas/categorias',data={'csrf_token':csrf_token,'acao':'familia',
        'nome':'Lixadeira de Piso','familia':'Lixamento de pisos','familia_anterior':'Lixadeiras'},follow_redirects=True)
    assert response.status_code==200 and 'Família de ferramentas atualizada.' in response.get_data(as_text=True)
    with conexao() as conn:
        assert conn.execute("SELECT familia FROM categorias_ferramenta WHERE nome='Lixadeira de Piso'").fetchone()[0]=='Lixamento de pisos'


def test_usuario_sem_ferramentas_nao_configura_familias(client_user):
    client, csrf, _ = client_user
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes'); registrar(conn,'Lixadeira de Piso 1',None)
    html=client.get('/movimentacoes?status=A%20conferir&visao=retiradas').get_data(as_text=True)
    assert 'Lixadeiras' in html and 'mov-group' in html
    assert 'Conferir situação' not in html and '>Devolver</a>' not in html
    response=client.post('/ferramentas/categorias',data={'csrf_token':csrf,'acao':'familia',
        'nome':'Lixadeira de Piso','familia':'Proibida','familia_anterior':'Lixadeiras'})
    assert response.status_code==302
    with conexao() as conn:
        assert conn.execute("SELECT familia FROM categorias_ferramenta WHERE nome='Lixadeira de Piso'").fetchone()[0] is None


def test_somente_leitura_nao_ganha_acoes_de_mutacao(client_viewer):
    client, _ = client_viewer
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        registrar(conn,'Lixadeira de Piso 1')
        registrar(conn,'Lixadeira de Teto 2',None)
    response=client.get('/movimentacoes?visao=retiradas')
    html=response.get_data(as_text=True)
    assert response.status_code==200 and 'Lixadeiras' in html
    assert 'Conferir situação' not in html and '>Devolver</a>' not in html and '>Editar</a>' not in html


def test_nome_de_familia_e_descricao_sao_escapados_no_html(client):
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        registrar(conn,'Lixadeira de Piso 1')
        conn.execute("UPDATE categorias_ferramenta SET familia=? WHERE nome='Lixadeira de Piso'", ('<script>alert(1)</script>',))
    html=client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    assert '<script>alert(1)</script>' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html


def test_ativas_contam_apenas_itens_em_campo_sem_alterar_o_lote(conn):
    conn.execute('DELETE FROM movimentacoes')
    ativa = registrar(conn, 'Lixadeira de Piso 2', pendente=1)
    registrar(conn, 'Lixadeira de Teto 7', 'Concluída', pendente=1)
    registrar(conn, 'Escada Alumínio 6m 3', 'Concluída')
    registrar(conn, 'Furadeira 1', None)
    registrar(conn, 'Esmerilhadeira 1', 'Concluída', lote='concluido')
    antes = [tuple(r) for r in conn.execute('SELECT * FROM movimentacoes ORDER BY id')]

    lotes, sugestoes, _ = listar(conn, 'Ativa')
    assert len(lotes) == 1
    lote = lotes[0]
    assert (lote['total'], lote['em_campo'], lote['devolvidos'], lote['a_conferir']) == (4, 1, 2, 1)
    assert len(lote['itens']) == len(lote['mov_ids']) == 4
    assert len(lote['grupos_ferramentas']) == 1
    grupo = lote['grupos_ferramentas'][0]
    assert grupo['nome'] == 'Lixadeiras'
    assert (grupo['total'], grupo['em_campo'], grupo['devolvidos'], grupo['a_conferir'], grupo['pendencias']) == (1, 1, 0, 0, 1)
    assert [i['mov_id'] for i in grupo['itens']] == [ativa]
    assert sugestoes == ['Lixadeira de Piso 2']
    assert [tuple(r) for r in conn.execute('SELECT * FROM movimentacoes ORDER BY id')] == antes


def test_html_ativas_exclui_devolvidas_dos_grupos_e_do_ver_todas(client):
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        registrar(conn, 'Lixadeira de Piso 2')
        registrar(conn, 'Lixadeira de Teto 7', 'Concluída')
        registrar(conn, 'Furadeira 4', 'Concluída')
    html = client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    assert '<span>Lixadeiras</span><span class="mov-quantity">1</span>' in html
    assert 'Lixadeira de Piso 2' in html
    assert 'Lixadeira de Teto 7' not in html and 'Furadeira 4' not in html
    assert '<span>Furadeiras</span>' not in html
    assert '>1 em campo</span>' in html and '1/3 em campo' not in html
    assert '>Ver todas (1)</button>' in html and '>Ver todas (3)</button>' not in html
    assert '<span class="mov-returned">' not in html
    assert 'historico?lote=lote-teste' in html


def test_incerta_separada_e_pendencia_de_devolvida_nao_inflam_ativas(client):
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        registrar(conn, 'Lixadeira de Piso 2')
        registrar(conn, 'Escada Fibra 3m 9', 'Concluída', pendente=1)
        incerta = registrar(conn, 'Furadeira 4', None)
    html = client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    assert '1 a conferir</span>' in html and '>Conferir situações</a>' in html
    assert 'Furadeira 4' not in html and 'Escada Fibra 3m 9' not in html
    assert '1 não devolvida</span>' not in html and 'data-mov-pending>' not in html
    conferir = client.get('/movimentacoes', query_string={**({'status': 'A conferir'}), 'visao': 'retiradas'}).get_data(as_text=True)
    assert 'Furadeira 4' in conferir and 'Conferir situação</a>' in conferir
    assert f'/regularizar/{incerta}' in conferir


def test_ultima_devolucao_remove_lote_das_ativas_e_preserva_concluidas(client):
    with conexao() as conn:
        conn.execute('DELETE FROM movimentacoes')
        ativa = registrar(conn, 'Lixadeira de Piso 2')
        registrar(conn, 'Furadeira 4', 'Concluída')
    assert 'Lixadeira de Piso 2' in client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    with conexao() as conn:
        conn.execute("UPDATE movimentacoes SET status='Concluída' WHERE id=?", (ativa,))
    html = client.get('/movimentacoes?visao=retiradas').get_data(as_text=True)
    assert 'Nenhuma movimentação ativa registrada' in html
    assert 'Lixadeira de Piso 2' not in html and 'Furadeira 4' not in html
    html = client.get('/movimentacoes', query_string={**({'status': 'Concluída'}), 'visao': 'retiradas'}).get_data(as_text=True)
    assert 'Lixadeira de Piso 2' in html and 'Furadeira 4' in html
    assert '2 devolvidas</span>' in html and '>Ver todas (2)</button>' in html
