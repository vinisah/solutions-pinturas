"""Integração da lista: grupos, filtros, dados atuais e ações autorizadas."""
from contextlib import closing
from html.parser import HTMLParser

import pytest
import database as db
from services.consulta_ferramentas import listar
from services.ferramentas_pecas import destinar
from services.manutencoes import abrir


def nova(conn, tipo='Ferramenta da lista', **dados):
    if tipo not in db.get_categorias_ferramenta(conn):
        db.insert_categoria_ferramenta(conn, tipo)
    return db.insert_ferramenta(conn, {'tipo': tipo, 'local': 'Depósito', **dados})


def test_agrupamento_preserva_tipos_ids_numeros_e_total(conn_clean):
    conn = conn_clean
    ids = [nova(conn, tipo) for tipo in ['Lixadeira de Piso','Lixadeira de Parede','Furadeira','Tipo novo']]
    result = listar(conn)
    assert result['total'] == 4 and result['total_categorias'] == 3
    grupo = next(g for g in result['grupos'] if g['nome']=='Lixadeiras')
    assert {f['id'] for f in grupo['itens']} == set(ids[:2])
    assert {f['label'] for f in grupo['itens']} == {'Lixadeira de Piso 1','Lixadeira de Parede 1'}


def test_familia_configurada_busca_sem_acento_e_contagem_filtrada(conn_clean):
    conn=conn_clean
    ids=[nova(conn,'Tipo próprio',local='Pátio de São José') for _ in range(6)]
    conn.execute("UPDATE categorias_ferramenta SET familia='Equipamentos elétricos' WHERE nome='Tipo próprio'")
    conn.execute("UPDATE ferramentas SET status='Manutenção' WHERE id=?",(ids[0],));conn.commit()
    result=listar(conn,'equipamentos eletricos','Disponível')
    assert len(result['items'])==5 and result['grupos'][0]['total']==6
    assert result['total']==6
    assert len(listar(conn,'sao jose')['items'])==6
    assert not listar(conn,'inexistente')['items']


def test_consulta_e_selecao_nao_alteram_ferramentas(conn_clean):
    conn=conn_clean;fid=nova(conn)
    before=[tuple(r) for r in conn.execute('SELECT * FROM ferramentas')]
    assert listar(conn,selecionada=fid,pode_editar=True)['detalhe']['item']['id']==fid
    assert listar(conn,selecionada=999999)['detalhe'] is None
    assert listar(conn,filtro='não encontra',selecionada=fid)['detalhe'] is None
    assert before==[tuple(r) for r in conn.execute('SELECT * FROM ferramentas')]


class Links(HTMLParser):
    def __init__(self,html):
        super().__init__();self.hrefs=[];self.feed(html)
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.hrefs.append(dict(attrs).get('href',''))


def page(client,fid,**query):
    response=client.get('/ferramentas',query_string={'ferramenta':fid,**query},headers={'X-Tools-Fragment':'1'})
    assert response.status_code==200
    return response.get_data(as_text=True)


def test_fragmento_seleciona_correta_preserva_texto_e_links_sem_js(client):
    with closing(db.get_conn()) as conn:
        a=nova(conn,local='Local A');b=nova(conn,local='Local B')
    html=page(client,b,filtro='Ferramenta da lista')
    assert f'data-selected="{b}"' in html and '<!DOCTYPE' not in html
    assert 'Local B' in html and f'/ferramentas/editar/{b}' in Links(html).hrefs
    assert f'/ferramentas/editar/{a}' not in Links(html).hrefs
    full=client.get('/ferramentas',query_string={'ferramenta':b}).get_data(as_text=True)
    assert 'id="tool-browser"' in full and 'data-tool-more' not in html
    assert f'/ferramentas/{b}/destinar-pecas' in Links(html).hrefs


def test_manutencao_conclusao_correta_e_ambiguidade(client):
    with closing(db.get_conn()) as conn:
        fid=nova(conn);mid=abrir(conn,{'ferramenta_id':fid})
    html=page(client,fid)
    assert f'/manutencoes/{mid}/concluir' in Links(html).hrefs
    assert '/movimentacoes/nova' not in Links(html).hrefs
    with closing(db.get_conn()) as conn:
        conn.execute("INSERT INTO manutencoes (ferramenta_id,tipo,data_entrada,status) VALUES (?,'Outra','2026-10-09','Em Manutenção')",(fid,));conn.commit()
    html=page(client,fid)
    assert 'Conferir manutenções' in html and f'/manutencoes/{mid}/concluir' not in Links(html).hrefs


def test_para_pecas_sem_retirada_e_com_reavaliacao_admin(client):
    with closing(db.get_conn()) as conn:
        fid=nova(conn)
        destinar(conn,fid,{'local_armazenamento':'Prateleira A','justificativa':'Motor queimado','confirmado':'1'},quem='Admin',versao=db.get_ferramenta(conn,fid)['versao'])
    html=page(client,fid,status='Para peças')
    assert 'Motor queimado' in html and 'Prateleira A' in html
    assert '/movimentacoes/nova' not in Links(html).hrefs
    assert f'/ferramentas/{fid}/reavaliar' in Links(html).hrefs
    assert f'/ferramentas/{fid}/destinar-pecas' not in Links(html).hrefs


def test_leitor_consulta_historico_sem_acoes_de_edicao(client_viewer):
    client,_=client_viewer
    with closing(db.get_conn()) as conn:fid=nova(conn)
    html=page(client,fid)
    assert f'/ferramentas/{fid}/componentes' in Links(html).hrefs
    assert 'tool-history' in html
    for text in ['Editar cadastro','Registrar retirada','Destinar para peças','Iniciar reavaliação']:
        assert text not in html


def test_operador_movimentacoes_ve_retirada_e_pendencia_sem_editar(client_user):
    client,_,responsavel=client_user
    with closing(db.get_conn()) as conn:fid=nova(conn)
    html=page(client,fid)
    assert '/movimentacoes/nova' in Links(html).hrefs and 'Editar cadastro' not in html
    with closing(db.get_conn()) as conn:
        mid=db.insert_movimentacao(conn,{'ferramenta_id':fid,'destino':'Obra','data':'2026-10-09','responsavel_id':responsavel})
        conn.execute('UPDATE movimentacoes SET nao_devolvida=1 WHERE id=?',(mid,));conn.commit()
    html=page(client,fid)
    assert 'Devolução pendente' in html and 'Revisar pendência' in html
    assert '/movimentacoes/nova' not in Links(html).hrefs


def test_fragmento_rejeita_anonimo_e_sem_permissao(client_anon,client_user):
    assert client_anon.get('/ferramentas',headers={'X-Tools-Fragment':'1'}).status_code==302
    client,_,_=client_user
    with closing(db.get_conn()) as conn:
        conn.execute("UPDATE usuarios SET perm_visualizacao=0,perm_ferramentas=0,perm_movimentacoes=0 WHERE username='comum'");conn.commit()
    assert client.get('/ferramentas',headers={'X-Tools-Fragment':'1'}).status_code in (302,403)


def test_escape_e_cache_de_fragmento(client):
    attack='<script>alert("x")</script>'
    with closing(db.get_conn()) as conn:fid=nova(conn,local=attack,observacoes=attack)
    response=client.get('/ferramentas',query_string={'ferramenta':fid},headers={'X-Tools-Fragment':'1'})
    assert attack not in response.get_data(as_text=True)
    assert '&lt;script&gt;' in response.get_data(as_text=True)
    assert response.headers['Cache-Control']=='no-store'
    assert 'X-Tools-Fragment' in response.headers['Vary']
