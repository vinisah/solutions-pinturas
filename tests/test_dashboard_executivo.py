from datetime import date
from contextlib import closing
import pytest
import database as db
from services.dashboard import distribuicao_ativa, atividade_recente, montar, instante
from services.consulta_estoque import listar


@pytest.fixture
def dashboard_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path/'dashboard.db'))
    db.init_db(seed=False)
    with closing(db.get_conn()) as conn:
        yield conn


def tool(conn, status='Em Uso', nome='Ferramenta de teste'):
    return conn.execute('INSERT INTO ferramentas(tipo,status) VALUES (?,?)',(nome,status)).lastrowid


def move(conn, fid, status='Ativa', destino='Obra de teste', data='2026-01-01', volta=None, origem='Depósito'):
    return conn.execute('''INSERT INTO movimentacoes(ferramenta_id,ferramenta_desc,status,destino,data,devolvido_em,origem)
        VALUES (?,'Equipamento histórico',?,?,?,?,?)''',(fid,status,destino,data,volta,origem)).lastrowid


def test_distribuicao_exclui_devolvidas_corrigidas_pecas_e_incertezas(dashboard_db):
    c=dashboard_db
    active=tool(c);move(c,active)
    for status in ('Concluída','Corrigida','Legado',None):
        move(c,tool(c),status=status)
    move(c,tool(c,'Para peças'));move(c,tool(c,'Manutenção'));move(c,None)
    c.commit()
    result=distribuicao_ativa(c)
    assert result['total']==1
    assert result['destinos']==[{'nome':'Obra de teste','quantidade':1,'percentual':100.0}]
    assert result['registros_inconsistentes']==3
    assert result['sem_retirada']==4


def test_ferramenta_duplicada_nao_inventa_dois_equipamentos(dashboard_db):
    c=dashboard_db
    fid=tool(c);move(c,fid,destino='Obra A');move(c,fid,destino='Obra B')
    same=tool(c);move(c,same,destino='Obra C');move(c,same,destino='Obra C')
    c.commit()
    result=distribuicao_ativa(c)
    assert result['total']==2 and result['duplicadas']==2
    assert {r['nome']:r['quantidade'] for r in result['destinos']}=={'Destino a conferir':1,'Obra C':1}


def test_destinos_normalizados_e_restante_preserva_total(dashboard_db):
    c=dashboard_db
    for destination in ('Obra São Pedro','  Obra  São Pedro  '):
        move(c,tool(c),destino=destination)
    for index in range(7):move(c,tool(c),destino=f'Local {index}')
    c.commit()
    result=distribuicao_ativa(c)
    assert result['total']==9 and len(result['destinos'])==5
    assert sum(r['quantidade'] for r in result['destinos'])==9
    assert next(r for r in result['destinos'] if r['nome']=='Obra São Pedro')['quantidade']==2
    assert result['destinos'][-1]['nome']=='Demais destinos'
    assert all(0<=r['percentual']<=100 for r in result['destinos'])


def test_eventos_ordenam_por_data_real_incluindo_retorno_de_retirada_antiga(dashboard_db):
    c=dashboard_db
    old=move(c,None,'Concluída',data='2025-10-01',volta='2026-03-01T01:30:00Z',origem='Almoxarifado B')
    newer=move(c,None,data='28/02/2026')
    move(c,None,'Corrigida',data='2026-04-01',volta='2026-04-02')
    invalid=move(c,None,'Concluída',data='2026-01-01',volta='inválido')
    move(c,None,'Legado',data='2026-05-01')
    c.commit()
    result=atividade_recente(c,10)
    assert [(r['id'],r['evento']) for r in result]==[(old,'Devolução'),(newer,'Saída'),(invalid,'Saída'),(old,'Saída')]
    assert result[0]['quando']=='28/02/2026 22:30'
    assert result[0]['local']=='Almoxarifado B' and result[1]['quando']=='28/02/2026'


@pytest.mark.parametrize('value',[None,'','inválido','2026-02-30','10000-01-01'])
def test_data_invalida_nao_gera_evento(value):
    assert instante(value) is None


def test_prioridades_sem_financeiro_e_criticos_iguais_as_tres_listas(dashboard_db,monkeypatch):
    c=dashboard_db
    monkeypatch.setattr('services.dashboard.hoje_br',lambda:date(2026,10,27))
    for kind,qty,minimum in [('Estoque',0,0),('EPI',1,1),('Uniforme',2,1)]:
        c.execute('INSERT INTO estoque(produto,tipo_item,categoria,epi,quantidade,estoque_min,preco_unit) VALUES (?,?,?,?,?,?,9876.54)',
            (kind,kind,kind,int(kind=='EPI'),qty,minimum))
    for entrada in ['2026-10-11','2026-10-12','2026-10-27','inválido']:
        c.execute("INSERT INTO manutencoes(data_entrada,status,custo) VALUES (?,'Em Manutenção',9876.54)",(entrada,))
    c.commit()
    before=c.total_changes
    grants={'estoque.ver','manutencoes.ver'}
    result=montar(c,grants.__contains__)
    assert result['manutencao']=={'abertas':4,'atrasadas':1}
    assert result['financeiro'] is None and result['stats']=={} and result['distribuicao'] is None
    assert [r['quantidade'] for r in result['reposicao']]==[listar(c,t)['contagens']['critico'] for t in ('Estoque','EPI','Uniforme')]
    assert sum(r['quantidade'] for r in result['reposicao'])==2
    assert c.total_changes==before and not c.in_transaction


def test_contexto_sem_acesso_nao_contem_dados_operacionais(dashboard_db):
    c=dashboard_db
    move(c,tool(c),destino='Destino confidencial')
    c.commit()
    result=montar(c,lambda _:False)
    assert result['stats']=={} and result['distribuicao'] is None and result['atividade']==[]
    assert result['reposicao'] is None and result['financeiro'] is None and result['meses'] is None
    assert 'Destino confidencial' not in str(result)


def test_contexto_nao_encerra_transacao_do_chamador(dashboard_db):
    c=dashboard_db
    c.execute('BEGIN')
    tool(c)
    before=c.total_changes
    montar(c,lambda _:False)
    assert c.in_transaction and c.total_changes==before
    c.rollback()
    assert c.execute('SELECT COUNT(*) FROM ferramentas').fetchone()[0]==0


def test_dashboard_renderiza_sem_js_escapa_texto_e_preserva_links(client):
    with closing(db.get_conn()) as c:
        fid=tool(c,nome='Teste seguro')
        move(c,fid,destino='<script>alert(1)</script>',data='2099-01-01')
        c.commit()
    html=client.get('/').get_data(as_text=True)
    assert 'Panorama da operação' in html and 'Resumo executivo' in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html and '<script>alert(1)</script>' not in html
    assert 'href="/movimentacoes/nova"' in html
    assert 'id="dashboard-months"' in html and 'chart.umd' not in html
    assert 'Indicadores detalhados' in html and 'dashboard.css?v=' in html


def test_epi_legado_sem_comprovante_nao_vira_nova_pendencia(dashboard_db):
    c=dashboard_db
    fid=c.execute("INSERT INTO funcionarios(nome,status) VALUES ('Pessoa teste','Ativo')").lastrowid
    eid=c.execute("INSERT INTO estoque(produto,tipo_item,categoria,epi,ca) VALUES ('EPI teste','EPI','EPI',1,'123')").lastrowid
    c.execute("INSERT INTO estoque_movimentos(estoque_id,produto,tipo,quantidade,funcionario_id,origem,referencia) VALUES (?,'EPI teste','Saída',1,?,'EPI','Pessoa teste')",(eid,fid))
    c.commit()
    assert montar(c,lambda p:p=='estoque.ver')['epi_pendentes']==0


def test_css_novo_participa_da_versao_de_cache(monkeypatch):
    import app
    seen=[]
    def mtime(path):
        seen.append(path)
        return 9999999999 if path.endswith('dashboard.css') else 1
    monkeypatch.setattr(app.os.path,'getmtime',mtime)
    assert app._asset_version()=='9999999999'
    assert any(p.endswith('dashboard.css') for p in seen)
