"""Busca aproximada, seção, saldo e permissões nas consultas de estoque."""
import re
from contextlib import closing
import pytest
import database as db
from services.consulta_estoque import listar, _buscar


def item(conn, produto, tipo='Uniforme', qtd=5, minimo=2, **campos):
    return db.insert_estoque(conn, {'produto': produto, 'tipo_item': tipo, 'tamanho': 'M',
        'ca': '12345' if tipo == 'EPI' else '', 'quantidade': qtd, 'estoque_min': minimo, **campos})


@pytest.mark.parametrize('query,produto,extra,acha,aproximada', [
    ('cmisa', 'Camisas manga longa', {}, True, True),
    ('cmisa', 'Camiseta Manga Longa Branca', {}, True, True),
    ('cmisa', 'Camisetas', {}, True, True),
    ('camisa', 'Camiseta Manga Longa Preta Usada', {}, True, True),
    ('cmaisa', 'Camisa', {}, True, True),
    ('camissa', 'Camisa', {}, True, True),
    ('camisa', 'Camisas', {}, True, False),
    ('CALCA', 'Calça de algodão', {}, True, False),
    ('manga camisa', 'Camisa manga longa', {}, True, False),
    ('cmisa gg', 'Camisas', {'tamanho': 'GG'}, True, True),
    ('cmisa g', 'Camisas', {'tamanho': 'GG'}, False, False),
    ('12354', 'Óculos', {'ca': '12345'}, False, False),
    ('1234', 'Óculos', {'ca': '12345'}, True, False),
    ('suvinil', 'Tinta acrílica', {'fornecedor': 'Suvinil'}, True, False),
    ('fachada', 'Tinta acrílica', {'observacoes': 'Uso em fachada'}, True, False),
    ('astronauta', 'Camisa', {}, False, False),
    ('%', 'Camisa', {}, False, False),
])
def test_criterios_de_busca(query, produto, extra, acha, aproximada):
    encontrados, aprox = _buscar([{'id':1, 'produto':produto, **extra}], query)
    assert bool(encontrados) == acha
    assert aprox == aproximada


def test_exato_tem_prioridade():
    encontrados, aprox = _buscar([{'id':1,'produto':'Camisa'}, {'id':2,'produto':'Camisas'},
                                {'id':3,'produto':'Camisaq'}], 'camisaq')
    assert [i['id'] for i in encontrados] == [3]
    assert not aprox


def test_camisa_exata_tem_prioridade_sobre_equivalencia():
    encontrados, aprox = _buscar([{'id':1,'produto':'Camisa social'},
                                {'id':2,'produto':'Camiseta'}], 'camisa')
    assert [i['id'] for i in encontrados] == [1]
    assert not aprox


@pytest.mark.parametrize('qtd,minimo,critico', [(0,0,True),(0,5,True),(2,2,True),(1.5,2,True),(3,2,False),(1,0,False)])
def test_limites_criticos(conn_clean, qtd, minimo, critico):
    iid=item(conn_clean,'Camisa de teste',qtd=qtd,minimo=minimo)
    result=listar(conn_clean,'Uniforme')
    assert result['items'][0]['id']==iid
    assert result['items'][0]['critico'] is critico
    assert result['contagens']=={'':1,'critico':int(critico),'adequado':int(not critico)}


def test_combina_busca_e_situacao_sem_misturar_secoes(conn_clean):
    a=item(conn_clean,'Camisas azuis',qtd=2)
    b=item(conn_clean,'Camisas brancas',qtd=5)
    item(conn_clean,'Calças',qtd=0)
    item(conn_clean,'Camisas para limpeza',tipo='Estoque',qtd=0)
    item(conn_clean,'Camisas de proteção',tipo='EPI',qtd=0)
    before=[tuple(r) for r in conn_clean.execute('SELECT * FROM estoque')]
    moves=[tuple(r) for r in conn_clean.execute('SELECT * FROM estoque_movimentos')]
    for situation, ids in [('',[a,b]),('critico',[a]),('adequado',[b])]:
        result=listar(conn_clean,'Uniforme','cmisa',situation)
        assert sorted(i['id'] for i in result['items'])==ids
        assert result['contagens']=={'':2,'critico':1,'adequado':1}
        assert result['aproximada'] and result['total']==3
    assert [tuple(r) for r in conn_clean.execute('SELECT * FROM estoque')]==before
    assert [tuple(r) for r in conn_clean.execute('SELECT * FROM estoque_movimentos')]==moves


def test_critico_sem_resultado_nao_muda_termo_exato(conn_clean):
    item(conn_clean,'Camisa',qtd=5)
    item(conn_clean,'Camisas',qtd=0)
    result=listar(conn_clean,'Uniforme','camisas','adequado')
    assert result['items']==[] and not result['aproximada']
    assert result['contagens']=={'':1,'critico':1,'adequado':0}


def test_total_financeiro_segue_os_itens_exibidos(conn_clean):
    item(conn_clean,'Camisa azul',qtd=2,preco_unit=10)
    item(conn_clean,'Camisa branca',qtd=1,preco_unit=None)
    item(conn_clean,'Camisa cinza',qtd=10,preco_unit=500)
    result=listar(conn_clean,'Uniforme','camisa','critico')
    assert result['valor_total']==20 and result['custos_pendentes']==1


@pytest.mark.parametrize('tipo,url', [('Estoque','/estoque'),('EPI','/estoque/epis'),('Uniforme','/estoque/uniformes')])
def test_pagina_e_fragmento_buscam_todos_os_itens_da_secao(client,tipo,url):
    with closing(db.get_conn()) as conn:
        iid=item(conn,'Camisas ensaio',tipo=tipo,qtd=0)
    query={'filtro':'cmisa','situacao':'critico'}
    full=client.get(url,query_string=query)
    partial=client.get(url,query_string=query,headers={'X-Stock-Fragment':'1'})
    assert full.status_code==partial.status_code==200
    html=full.get_data(as_text=True); fragment=partial.get_data(as_text=True)
    assert f'data-stock-id="{iid}"' in html and f'data-stock-id="{iid}"' in fragment
    assert 'Busca aproximada' in fragment and 'data-situation="critico"' in fragment
    assert re.findall(r'data-stock-id="(\d+)"',html)==re.findall(r'data-stock-id="(\d+)"',fragment)
    assert '<html' not in fragment and 'stock-search' in html
    assert 'no-store' in partial.headers['Cache-Control'] and 'X-Stock-Fragment' in partial.headers['Vary']


@pytest.mark.parametrize('url',['/estoque','/estoque/epis','/estoque/uniformes'])
def test_consulta_exige_login_inclusive_fragmento(client_anon,url):
    response=client_anon.get(url,headers={'X-Stock-Fragment':'1'})
    assert response.status_code==302 and '/login' in response.location


def test_operador_nao_recebe_precos_no_fragmento(client_user):
    client,_,_=client_user
    with closing(db.get_conn()) as conn:
        iid=item(conn,'Camisa financeira',qtd=0,preco_unit=98765.43)
    html=client.get('/estoque/uniformes?filtro=cmisa',headers={'X-Stock-Fragment':'1'}).get_data(as_text=True)
    assert f'data-stock-id="{iid}"' in html
    assert 'Preço Unit.' not in html and 'Valor conhecido' not in html and '98.765' not in html


def test_leitor_sem_acoes_de_escrita(client_viewer):
    client,_=client_viewer
    with closing(db.get_conn()) as conn:
        iid=item(conn,'Camisa somente leitura')
    html=client.get('/estoque/uniformes?filtro=camisa',headers={'X-Stock-Fragment':'1'}).get_data(as_text=True)
    assert f'/estoque/{iid}/historico' in html
    assert f'/estoque/{iid}/entrada' not in html and f'/estoque/editar/{iid}' not in html


def test_usuario_sem_permissao_nao_consulta(client):
    with client.session_transaction() as s:
        uid=s['user_id']
    with closing(db.get_conn()) as conn:
        conn.execute("UPDATE usuarios SET role='user',perm_estoque=0,perm_visualizacao=0 WHERE id=?",(uid,))
        conn.commit()
    response=client.get('/estoque',headers={'X-Stock-Fragment':'1'})
    assert response.status_code in (302,403)


def test_entrada_escapada_e_filtro_invalido(client):
    response=client.get('/estoque',query_string={'filtro':'<img src=x onerror=alert(1)>','situacao':'invalida'},headers={'X-Stock-Fragment':'1'})
    html=response.get_data(as_text=True)
    assert response.status_code==200 and '<img src=x' not in html
    assert 'data-situation=""' in html


def test_normaliza_pesquisa_longa(conn_clean):
    result=listar(conn_clean,'Estoque','x'*1000,'critico')
    assert len(result['filtro'])==120 and not result['items']
