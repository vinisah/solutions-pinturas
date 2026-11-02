"""Consulta independente da devolução, com dados e perfis isolados."""
from contextlib import closing
import pytest
import database as db
from services.locais_movimentacoes import consultar
from services.dashboard import distribuicao_ativa
from tests.test_permissoes_granulares import login_perfil


@pytest.fixture
def local_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path/'locais.db'))
    db.init_db(seed=False)
    with closing(db.get_conn()) as c:
        yield c


def tool(c, number=1, status='Em Uso', tipo='Lixadeira Elétrica'):
    return c.execute('INSERT INTO ferramentas(tipo,numero_tipo,status) VALUES (?,?,?)',
        (tipo,number,status)).lastrowid


def move(c, fid, destino='Obra São João', status='Ativa', nome='Lixadeira Elétrica 1',
         responsavel='Júlio', lote=None, pessoa=None):
    return c.execute('''INSERT INTO movimentacoes(ferramenta_id,ferramenta_desc,status,
        destino,responsavel_nome,responsavel_id,lote_id,data,origem) VALUES (?,?,?,?,?,?,?,'2026-10-28','Depósito')''',
        (fid,nome,status,destino,responsavel,pessoa,lote)).lastrowid


def test_locais_unem_retiradas_sem_contar_historico_ou_estados_incompativeis(local_db):
    c=local_db
    for i in range(1,61):
        move(c,tool(c,i),nome=f'Lixadeira Elétrica {i}',lote=f'lote-{i}')
    for state in ('Concluída','Corrigida','Legado',None):
        move(c,tool(c),status=state,nome='Não deve aparecer')
    for state in ('Disponível','Manutenção','Para peças'):
        move(c,tool(c,status=state),nome='Estado incompatível')
    move(c,None,nome='Excluída')
    c.commit()
    changes=c.total_changes
    result=consultar(c)
    assert result['total']==60 and len(result['locais'])==1
    assert sum(len(g['itens']) for g in result['locais'][0]['grupos'])==60
    assert result['inconsistentes']==4
    assert result['total']==distribuicao_ativa(c)['total']
    assert c.total_changes==changes and not c.in_transaction


def test_busca_por_local_responsavel_e_numero_preserva_total_do_local(local_db):
    c=local_db
    move(c,tool(c,1),nome='Lixadeira Elétrica 1')
    move(c,tool(c,10),nome='Lixadeira Elétrica 10',destino='  obra  sao joao  ')
    move(c,tool(c,2),nome='Lixadeira Elétrica 2',destino='Obra B',responsavel='Outra pessoa')
    c.commit()
    for query in ('sao joao','julio','Lixadeira 1'):
        result=consultar(c,query)
        assert len(result['locais'])==1 and result['total']==2
    matches=[i for g in consultar(c,'Lixadeira 1')['locais'][0]['grupos'] for i in g['itens'] if i['encontrado']]
    assert [i['nome'] for i in matches]==['Lixadeira Elétrica 1']
    assert consultar(c,'inexistente')['total']==0


def test_duplicadas_aparecem_uma_vez_e_preservam_ids_de_cada_retirada(local_db):
    c=local_db
    fid=tool(c)
    a=move(c,fid,destino='Obra A',lote='lote-a')
    b=move(c,fid,destino='Obra B')
    c.commit()
    result=consultar(c)
    assert result['duplicadas']==1 and result['total']==1
    local=result['locais'][0]
    assert local['nome']=='Destino a conferir' and local['conflitante']
    item=local['grupos'][0]['itens'][0]
    assert item['id']==fid
    assert {r['lote_id'] for r in item['retiradas']}=={'lote-a',f'single-{b}'}
    assert {r['id'] for r in item['retiradas']}=={a,b}


def test_numero_do_local_nao_confunde_busca_da_ferramenta_e_ordem_e_numerica(local_db):
    c=local_db
    for number in (10,2,1):
        move(c,tool(c,number),nome=f'Lixadeira {number}',destino='Obra 2')
    c.commit()
    group=consultar(c,'Lixadeira 2')['locais'][0]['grupos'][0]
    assert [i['nome'] for i in group['itens']]==['Lixadeira 1','Lixadeira 2','Lixadeira 10']
    assert [i['nome'] for i in group['itens'] if i['encontrado']]==['Lixadeira 2']


def test_familias_configuradas_sem_rebatizar_snapshot(local_db):
    c=local_db
    c.execute("INSERT INTO categorias_ferramenta(nome,familia) VALUES ('Categoria nova','Grupo escolhido')")
    fid=tool(c,tipo='Categoria nova')
    move(c,fid,nome='Nome histórico 1')
    c.commit()
    group=consultar(c)['locais'][0]['grupos'][0]
    assert group['nome']=='Grupo escolhido' and group['itens'][0]['nome']=='Nome histórico 1'


def test_consulta_nao_modifica_transacao_do_chamador(local_db):
    c=local_db
    c.execute('BEGIN')
    move(c,tool(c))
    changes=c.total_changes
    consultar(c)
    assert c.in_transaction and c.total_changes==changes
    c.rollback()


def test_leitor_consulta_retiradas_sem_devolver_e_texto_e_escapado(login_perfil, conn):
    tc,_,fid=login_perfil(['movimentacoes.ver'])
    tid=tool(conn)
    mid=move(conn,tid,destino='<script>local</script>',pessoa=fid)
    conn.commit()
    response=tc.get('/movimentacoes')
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert 'Lixadeira Elétrica 1' in html
    assert 'Visualização de movimentações' not in html
    assert 'movements-toolbar-actions' in html
    assert '&lt;script&gt;local&lt;/script&gt;' in html
    assert '<script>local</script>' not in html
    assert 'Registrar devolução' not in html
    assert tc.get(f'/movimentacoes/devolver/single-{mid}').status_code==302
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(mid,)).fetchone()[0]=='Ativa'


def test_operador_consulta_terceiros_mas_so_devolve_proprio(login_perfil, conn):
    tc,_,fid=login_perfil(['movimentacoes.operar'])
    own=move(conn,tool(conn),lote='minha-retirada',pessoa=fid)
    move(conn,tool(conn,2),lote='retirada-terceiro',pessoa=None)
    conn.commit()
    html=tc.get('/movimentacoes').get_data(as_text=True)
    assert '/movimentacoes/devolver/minha-retirada' in html
    assert '/movimentacoes/devolver/retirada-terceiro' not in html
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(own,)).fetchone()[0]=='Ativa'


@pytest.mark.parametrize('url',['/movimentacoes?visao=retiradas','/movimentacoes?status=Concluída',
    '/obras','/obras/nova','/funcionarios','/funcionarios/novo','/clientes','/clientes/novo',
    '/equipes','/equipes/nova','/manutencoes','/pedidos','/estoque/novo','/kits','/setup','/relatorios'])
def test_telas_reorganizadas_renderizam(client,url):
    response=client.get(url)
    assert response.status_code==200, (url,response.status_code)
    html=response.get_data(as_text=True)
    assert 'interface.css?v=' in html and 'interface.js?v=' in html
