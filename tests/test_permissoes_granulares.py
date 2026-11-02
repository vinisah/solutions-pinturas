"""Perfis, escopo de terceiros e limites financeiros em banco isolado."""
from html.parser import HTMLParser
import json
import pytest
import database as db
from permissoes import concessoes, normalizar, serializar, TODAS, do_legado
from services.movimentacoes import retirar_lote
from tests.forms import post_form


@pytest.fixture
def login_perfil(conn, monkeypatch):
    import app
    monkeypatch.setitem(app.app.config, 'TESTING', True)
    count = [0]
    def login(grants, vinculado=True):
        count[0] += 1
        fid = conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Pessoa Ficticia Auditoria','Ativo')").lastrowid if vinculado else None
        conn.commit()
        name = f'auditor_{count[0]}'
        uid = db.insert_usuario(conn, {'nome':'Perfil de teste','username':name,'senha':'PerfilSeguro@79Boa',
                                      'role':'user','ativo':1,'funcionario_id':fid,
                                      'modelo_permissoes':'1', **{'acesso_'+g:'1' for g in grants}})
        tc = app.app.test_client()
        tc.get('/login')
        with tc.session_transaction() as s: csrf=s['csrf_token']
        tc.post('/login', data={'username':name,'password':'PerfilSeguro@79Boa','csrf_token':csrf})
        with tc.session_transaction() as s: assert s['user_id']==uid
        return tc, uid, fid
    return login


PROFILES = [
    ('consulta', ['ferramentas.ver','estoque.ver','movimentacoes.ver','kits.ver','diario.ver'],
     ['/ferramentas','/estoque','/movimentacoes','/kits','/diarios','/api/ferramentas','/api/estoque'],
     ['/ferramentas/nova','/estoque/novo','/movimentacoes/nova','/kits/retirar','/diarios/novo','/pedidos']),
    ('solicitante', ['pedidos.operar'], ['/pedidos','/pedidos/novo','/api/pedidos/buscar_item?q=tinta'],
     ['/estoque','/estoque/novo','/funcionarios','/movimentacoes']),
    ('almoxarife', ['movimentacoes.terceiros','kits.terceiros','estoque.operar','pedidos.atender'],
     ['/movimentacoes/nova','/kits/retirar','/estoque','/pedidos','/ferramentas'],
     ['/funcionarios','/funcionarios/novo','/ferramentas/nova','/estoque/novo','/cadastros/kits/novo','/pedidos/novo']),
    ('cadastro_ferramentas', ['ferramentas.gerenciar'], ['/ferramentas/nova','/ferramentas/categorias','/cadastros'],
     ['/movimentacoes/nova','/manutencoes','/estoque/novo']),
    ('manutencao', ['manutencoes.operar'], ['/manutencoes','/ferramentas'], ['/ferramentas/nova','/movimentacoes/nova']),
    ('cadastro_estoque', ['estoque.gerenciar'], ['/estoque','/estoque/novo','/cadastros'], ['/pedidos/novo','/funcionarios']),
    ('rh', ['funcionarios.gerenciar'], ['/funcionarios','/funcionarios/novo'], ['/movimentacoes','/kits']),
    ('diario', ['diario.operar'], ['/diarios','/diarios/novo'], ['/clientes','/equipes','/obras/nova']),
    ('apoio_obras', ['apoio_obras.gerenciar'], ['/clientes','/equipes','/clientes/novo'], ['/diarios','/obras/nova']),
    ('financeiro_estoque', ['estoque.financeiro'], ['/estoque','/api/estoque'], ['/estoque/novo','/pedidos/novo']),
    ('sem_acesso', [], ['/'], ['/ferramentas','/estoque','/api/estoque','/api/ferramentas','/relatorios']),
]


@pytest.mark.parametrize('name,grants,allowed,denied', PROFILES, ids=[p[0] for p in PROFILES])
def test_perfis_funcionais(login_perfil, name, grants, allowed, denied):
    tc,_,_=login_perfil(grants)
    for url in allowed:
        assert tc.get(url).status_code==200, (name,url)
    for url in denied+['/setup','/admin/lixeira','/centro-custo']:
        response=tc.get(url)
        assert response.status_code==(403 if url.startswith('/api/') else 302), (name,url)
        if url.startswith('/api/'): assert response.is_json


@pytest.mark.parametrize('grant', sorted(TODAS))
def test_concessoes_individuais_sem_poder_administrativo(login_perfil, grant):
    tc,_,_=login_perfil([grant])
    assert tc.get('/').status_code==200
    assert tc.get('/setup').status_code==302
    assert tc.get('/setup/usuarios/novo').status_code==302
    assert tc.get('/admin/lixeira').status_code==302


def ferramenta(conn):
    tipo=conn.execute('SELECT nome FROM categorias_ferramenta LIMIT 1').fetchone()[0]
    db.insert_ferramenta(conn,{'tipo':tipo,'status':'Disponível'})
    return conn.execute('SELECT MAX(id) FROM ferramentas').fetchone()[0]


def lote(conn, fid):
    fer=ferramenta(conn)
    mids,_=retirar_lote(conn,[fer],{'responsavel_id':fid,'data':'2026-10-21','destino':'Obra ficticia'},'Teste')
    key=conn.execute('SELECT lote_id FROM movimentacoes WHERE id=?',(mids[0],)).fetchone()[0]
    return key,mids[0],fer


def test_movimentacoes_terceiros_independe_de_rh_e_bloqueia_post_forjado(login_perfil,conn):
    tc,uid,fid=login_perfil(['movimentacoes.operar','funcionarios.gerenciar'])
    other=conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Outra Pessoa Ficticia','Ativo')").lastrowid
    conn.commit()
    own,own_mid,_=lote(conn,fid)
    foreign,mid,fer=lote(conn,other)
    for url in (f'/movimentacoes/editar/{foreign}', f'/movimentacoes/devolver/{foreign}', f'/ferramentas/{fer}/nao-devolvida'):
        assert tc.get(url).status_code==302
    # CSRF válido e token de uma operação própria não autorizam atuar por terceiros.
    from tests.forms import form_data
    payload=form_data(tc,f'/movimentacoes/devolver/{own}',{'voltou':str(mid)})
    assert tc.post(f'/movimentacoes/devolver/{foreign}',data=payload).status_code==302
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(mid,)).fetchone()[0]=='Ativa'
    html=tc.get('/movimentacoes').get_data(as_text=True)
    assert f'/movimentacoes/devolver/{foreign}' not in html
    assert f'/movimentacoes/devolver/{own}' in html
    # Concessão explícita atualizada é lida na próxima requisição, sem novo login.
    conn.execute('UPDATE usuarios SET permissoes_json=? WHERE id=?',(serializar(['movimentacoes.terceiros']),uid));conn.commit()
    assert tc.get('/funcionarios').status_code==302
    assert tc.get(f'/movimentacoes/devolver/{foreign}').status_code==200
    post_form(tc,f'/movimentacoes/devolver/{foreign}',data={'voltou':str(mid)})
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?',(mid,)).fetchone()[0]=='Concluída'


def test_comprovante_da_propria_retirada_sem_relatorios_gerais(login_perfil,conn):
    tc,_,fid=login_perfil(['movimentacoes.operar'])
    _,mid,_=lote(conn,fid)
    other=conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Pessoa Externa Ficticia','Ativo')").lastrowid;conn.commit()
    _,foreign,_=lote(conn,other)
    assert tc.get(f'/documento/retirada/{mid}').status_code==200
    assert tc.get(f'/documento/retirada/{mid}/pdf').status_code==200
    assert tc.get(f'/documento/retirada/{foreign}').status_code==302
    assert tc.get(f'/documento/retirada/{foreign}/pdf').status_code==302
    assert tc.get('/relatorios').status_code==302


def test_busca_consulta_sem_exigir_edicao_e_notificacao(login_perfil,conn):
    eid=conn.execute("INSERT INTO estoque(produto,quantidade,estoque_min,preco_unit) VALUES ('MaterialConsultaAudit',1,2,9876.54)").lastrowid;conn.commit()
    tc,_,_=login_perfil(['estoque.ver'])
    result=tc.get('/api/search?q=MaterialConsultaAudit').get_json()
    assert result['total']==1
    target=result['results'][0]['url']
    assert target==f'/estoque/item/{eid}'
    assert tc.get(target).status_code==200
    assert tc.get(f'/api/estoque/{eid}/historico').status_code==200
    assert any('MaterialConsultaAudit' in n['msg'] for n in tc.get('/api/notificacoes').get_json()['notificacoes'])
    assert '9876.54' not in tc.get('/api/estoque').get_data(as_text=True)
    assert '9.876,54' not in tc.get('/estoque').get_data(as_text=True)


def test_cadastros_e_diario_nao_oferecem_acoes_bloqueadas(login_perfil):
    tc,_,_=login_perfil(['kits.gerenciar','diario.ver'])
    html=tc.get('/cadastros').get_data(as_text=True)
    for target in ('/ferramentas/nova','/funcionarios/novo','/estoque/novo','/obras/nova'):
        assert f'href="{target}"' not in html
    assert 'href="/cadastros/kits/novo"' in html
    assert 'href="/diarios/novo"' not in tc.get('/diarios').get_data(as_text=True)
    assert 'href="/kits/retirar"' not in tc.get('/kits').get_data(as_text=True)


def test_solicitante_tem_botao_e_nao_atende_pedido(login_perfil,conn):
    tc,_,_=login_perfil(['pedidos.operar'])
    html=tc.get('/pedidos').get_data(as_text=True)
    assert 'href="/pedidos/novo"' in html
    assert 'href="/estoque/novo"' not in html
    with tc.session_transaction() as s: csrf=s['csrf_token']
    assert tc.post('/pedidos/999999/iniciar',data={'csrf_token':csrf}).status_code==302
    assert tc.get('/pedidos/999999/concluir').status_code==302


def test_financeiro_manutencao_independente_e_historico_liberado(login_perfil,conn):
    fer=ferramenta(conn)
    mid=db.insert_manutencao(conn,{'ferramenta_id':fer})
    db.concluir_manutencao(conn,mid,{'descricao':'DiagnosticoAuditUnico','responsavel':'Oficina ficticia','custo':'9876.54'})
    tc,uid,_=login_perfil(['manutencoes.ver'])
    html=tc.get('/manutencoes').get_data(as_text=True)
    assert 'DiagnosticoAuditUnico' in html and '9.876,54' not in html
    assert 'DiagnosticoAuditUnico' in tc.get(f'/ferramentas?ferramenta={fer}').get_data(as_text=True)
    assert '9876.54' not in tc.get(f'/api/ferramenta/{fer}/historico').get_data(as_text=True)
    conn.execute('UPDATE usuarios SET permissoes_json=? WHERE id=?',(serializar(['manutencoes.financeiro']),uid));conn.commit()
    assert '9.876,54' in tc.get('/manutencoes').get_data(as_text=True)


def test_json_invalido_nao_recupera_permissoes_legadas(login_perfil,conn):
    tc,uid,_=login_perfil(['estoque.operar'])
    conn.execute("UPDATE usuarios SET perm_estoque=1,permissoes_json='invalido' WHERE id=?",(uid,));conn.commit()
    assert tc.get('/estoque').status_code==302
    assert tc.get('/api/estoque').status_code==403


def test_sem_vinculo_bloqueia_configuracao_incompleta(conn):
    with pytest.raises(db.ValidationError,match='Vincule um funcionário'):
        db.insert_usuario(conn,{'username':'semvinculo','nome':'Ficticio','senha':'PerfilSeguro@79Boa','role':'user',
                                'ativo':1,'modelo_permissoes':'1','acesso_movimentacoes.operar':'1'})


def test_formulario_admin_renderiza_catalogo(client):
    response=client.get('/setup/usuarios/novo')
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert 'name="modelo_permissoes"' in html
    for grant in TODAS: assert 'name="acesso_'+grant+'"' in html


def test_todos_templates_compilam(client):
    import app
    for name in app.app.jinja_env.list_templates():
        app.app.jinja_env.get_template(name)


def test_migracao_legada_preserva_especiais_restritos():
    for flag in ('ferramentas','movimentacoes','kits','estoque','obras','funcionarios','relatorios','cadastros','visualizacao','diario'):
        grants=do_legado({'perm_'+flag:1})
        assert not any(p.endswith(('.aprovar','.corrigir','.reavaliar','.ajustar','.excluir')) for p in grants)
        assert 'estoque.financeiro' not in grants
        assert 'movimentacoes.terceiros' not in grants and 'kits.terceiros' not in grants
    assert 'movimentacoes.terceiros' in do_legado({'perm_movimentacoes':1,'perm_funcionarios':1})
    assert 'manutencoes.financeiro' in do_legado({'perm_ferramentas':1})
    assert 'obras.financeiro' in do_legado({'perm_obras':1})


@pytest.mark.parametrize('invalid',[None,{},'estoque.ver',['__admin__'],['estoque.ver',None]])
def test_rejeita_concessao_desconhecida(invalid):
    with pytest.raises(ValueError): normalizar(invalid)


def test_coluna_aditiva_preserva_permissoes_anteriores(conn):
    before=[tuple(r) for r in conn.execute('SELECT id,role,perm_ferramentas,perm_estoque,perm_visualizacao FROM usuarios ORDER BY id')]
    db._ensure_columns(conn)
    assert before==[tuple(r) for r in conn.execute('SELECT id,role,perm_ferramentas,perm_estoque,perm_visualizacao FROM usuarios ORDER BY id')]


def test_formulario_salva_concessoes_e_revoga_sessao(client, login_perfil, conn):
    tc, uid, fid = login_perfil(['movimentacoes.operar'])
    from tests.forms import form_data
    data = form_data(client, f'/setup/usuarios/editar/{uid}', {
        'nome':'Perfil atualizado', 'role':'user', 'ativo':'1',
        'funcionario_id':str(fid), 'modelo_permissoes':'1',
        'acesso_pedidos.operar':'1', 'senha':''})
    # Simula desmarcar todas as opções anteriores e escolher apenas Solicitar.
    for key in list(data):
        if key.startswith('acesso_') and key != 'acesso_pedidos.operar': data.pop(key)
    assert client.post(f'/setup/usuarios/editar/{uid}', data=data).status_code==302
    user = db.get_usuario_id(conn,uid)
    assert concessoes(user)==frozenset({'pedidos.ver','pedidos.operar'})
    assert tc.get('/pedidos').status_code==302  # sessão revogada pela alteração
    html=client.get(f'/setup/usuarios/editar/{uid}').get_data(as_text=True)
    assert 'name="acesso_pedidos.operar" value="1" checked' in html
    assert 'Pedidos' in client.get('/setup').get_data(as_text=True)
    with pytest.raises(db.ValidationError,match='Reabra'):
        db.update_usuario(conn,uid,{'nome':'Formulário antigo','perm_estoque':'1'})


def test_setores_consulta_sem_liberar_obras_ou_cadastro(login_perfil, conn):
    oid=conn.execute("INSERT INTO obras(nome,status) VALUES ('Obra de teste','Em Andamento')").lastrowid
    conn.commit()
    tc,_,_=login_perfil(['apoio_obras.ver'])
    assert tc.get('/setores').status_code==200
    url=f'/obras/{oid}/setores'
    assert f'href="{url}"' in tc.get('/setores').get_data(as_text=True)
    assert 'name="nome"' not in tc.get(url).get_data(as_text=True)
    with tc.session_transaction() as s: csrf=s['csrf_token']
    assert tc.post(url,data={'csrf_token':csrf,'nome':'Forjado'}).status_code==302
    assert conn.execute('SELECT COUNT(*) FROM obra_setores WHERE obra_id=?',(oid,)).fetchone()[0]==0
    assert tc.get('/obras').status_code==302


def test_kit_proprio_terceiros_e_aprovacao_separados(login_perfil, conn):
    from tests.test_sec_kit import _kit_retirado
    eid,_,rid=_kit_retirado(conn)
    tc,uid,fid=login_perfil(['kits.operar','funcionarios.gerenciar'])
    conn.execute('UPDATE kit_retiradas SET responsavel_id=? WHERE id=?',(fid,rid));conn.commit()
    assert tc.get(f'/kits/devolver/{rid}').status_code==200
    other,_,_=login_perfil(['kits.operar','funcionarios.gerenciar'])
    assert other.get(f'/kits/devolver/{rid}').status_code==302
    post_form(tc,f'/kits/devolver/{rid}',data={f'ok_{eid}':'4'})
    assert db.get_kit_retirada(conn,rid)['status']=='Aguardando Aprovação'
    assert tc.get(f'/kits/aprovar/{rid}').status_code==302
    approver,_,_=login_perfil(['kits.aprovar'])
    assert approver.get('/kits/retirar').status_code==302
    post_form(approver,f'/kits/aprovar/{rid}')
    assert db.get_kit_retirada(conn,rid)['status']=='Devolvido'


def test_api_sem_sessao_responde_json():
    import app
    response=app.app.test_client().get('/api/estoque')
    assert response.status_code==401 and response.is_json


def test_pendencia_sem_retirada_ativa_nao_gera_erro(login_perfil, conn):
    fer=ferramenta(conn)
    tc,_,_=login_perfil(['movimentacoes.terceiros'])
    assert tc.get(f'/ferramentas/{fer}/nao-devolvida').status_code==302
    assert db.get_ferramenta(conn,fer)['status']=='Disponível'
