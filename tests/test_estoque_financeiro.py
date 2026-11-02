"""Proteção de dados financeiros sem impedir operações físicas."""
import pytest
import database as db
from tests.forms import post_form


def cadastro():
    conn=db.get_conn()
    try:
        eid=db.insert_estoque(conn,{'produto':'Item financeiro fictício','quantidade':2,'unidade':'UN','preco_unit':123.45})
        db.update_estoque(conn,eid,{'preco_unit':678.91},usuario='Administrador fictício')
        return eid
    finally: conn.close()


def test_operador_api_sem_financeiro(client_user):
    tc,_,_=client_user;eid=cadastro()
    item=next(r for r in tc.get('/api/estoque').get_json() if r['id']==eid)
    assert 'preco_unit' not in item
    for movimento in tc.get(f'/api/estoque/{eid}/historico').get_json():
        assert 'valor_unit' not in movimento and 'valor_total' not in movimento
        assert '678.91' not in str(movimento) and '123.45' not in str(movimento)


@pytest.mark.parametrize('pagina',['historico','entrada','saida'])
def test_operador_historico_sem_preco_inclusive_formularios(client_user,pagina):
    tc,_,_=client_user;eid=cadastro()
    html=tc.get(f'/estoque/{eid}/{pagina}').get_data(as_text=True)
    assert '678.91' not in html and '123.45' not in html
    assert 'Cadastro' in html


def test_leitor_historico_sem_preco(client_viewer):
    tc,_=client_viewer;eid=cadastro()
    html=tc.get(f'/estoque/{eid}/historico').get_data(as_text=True)
    assert '678.91' not in html and '123.45' not in html


def test_operador_edita_sem_alterar_preco_forjado(client_user):
    tc,_,_=client_user;eid=cadastro()
    url=f'/estoque/editar/{eid}'
    html=tc.get(url).get_data(as_text=True)
    assert 'name="preco_unit"' not in html and '678.91' not in html
    resposta=post_form(tc,url,data={'produto':'Nome corrigido','preco_unit':'1','tipo_item':'Estoque','unidade':'UN'})
    assert resposta.status_code==302
    conn=db.get_conn()
    try:
        item=db.get_estoque_item(conn,eid)
        assert item['produto']=='Nome corrigido' and item['preco_unit']==678.91
    finally: conn.close()


def test_administrador_conserva_dados_financeiros(client):
    eid=cadastro()
    assert 'value="678,91"' in client.get(f'/estoque/editar/{eid}').get_data(as_text=True)
    assert '123.45' in client.get(f'/estoque/{eid}/historico').get_data(as_text=True)
    item=next(r for r in client.get('/api/estoque').get_json() if r['id']==eid)
    assert item['preco_unit']==678.91


def test_post_forjado_nao_altera_preco(client_user):
    tc,_,_=client_user;eid=cadastro()
    resposta=post_form(tc,f'/estoque/editar/{eid}',data={
        'produto':'Nome corrigido','preco_unit':'1','tipo_item':'Estoque','unidade':'UN'})
    assert resposta.status_code==302
    conn=db.get_conn()
    try:
        item=db.get_estoque_item(conn,eid)
        assert item['produto']=='Nome corrigido'
        assert item['preco_unit']==678.91
    finally: conn.close()


def test_edicao_sem_preco_preserva_valor_ausente(client_user):
    tc,_,_=client_user;eid=cadastro()
    conn=db.get_conn()
    try:
        conn.execute('UPDATE estoque SET preco_unit=NULL WHERE id=?',(eid,))
        conn.commit()
    finally: conn.close()
    resposta=post_form(tc,f'/estoque/editar/{eid}',data={
        'produto':'Nome sem custo confirmado','tipo_item':'Estoque','unidade':'UN'})
    assert resposta.status_code==302
    conn=db.get_conn()
    try:
        assert db.get_estoque_item(conn,eid)['preco_unit'] is None
    finally: conn.close()


def test_operador_cadastra_sem_impor_preco(client_user):
    tc,_,_=client_user
    resposta=post_form(tc,'/estoque/novo',data={'produto':'Novo sem preço confirmado',
        'quantidade':'2','preco_unit':'999','unidade':'UN','tipo_item':'Estoque'})
    assert resposta.status_code==302
    conn=db.get_conn()
    try:
        item=conn.execute("SELECT * FROM estoque WHERE produto='Novo sem preço confirmado'").fetchone()
        assert item is not None and item['preco_unit'] is None and item['quantidade']==2
    finally: conn.close()


@pytest.mark.parametrize('preco,esperado',[(None,None),('',None),(0,0),('10,50',10.5)])
def test_saida_distingue_custo_ausente_de_zero(conn,preco,esperado):
    eid=db.insert_estoque(conn,{'produto':'Material custo conferido','quantidade':3,'preco_unit':preco})
    ok,_=db.registrar_saida_estoque(conn,eid,2,'Uso fictício','','Conferente')
    assert ok
    movimento=db.get_estoque_movimentos_item(conn,eid)[0]
    assert movimento['valor_unit']==esperado
    assert movimento['valor_total']==(esperado*2 if esperado is not None else None)
    from services.custos import conferir_movimento
    assert conferir_movimento(movimento)['custo_a_conferir']==(esperado is None)


def test_preco_legado_ilegivel_preservado_ao_editar_nome(conn):
    eid=db.insert_estoque(conn,{'produto':'Legado','quantidade':2})
    conn.execute("UPDATE estoque SET preco_unit='ilegível' WHERE id=?",(eid,));conn.commit()
    db.update_estoque(conn,eid,{'produto':'Legado conferido'})
    assert db.get_estoque_item(conn,eid)['preco_unit']=='ilegível'
    assert db.get_estoque_movimentos_item(conn,eid)[0]['valor_unit'] is None


def test_admin_lista_sinaliza_preco_ausente(client):
    conn=db.get_conn()
    try:
        db.insert_estoque(conn,{'produto':'Produto sem custo informado','quantidade':2})
    finally: conn.close()
    html=client.get('/estoque').get_data(as_text=True)
    assert 'A conferir' in html and 'fora deste total' in html


def test_notificacao_de_obra_data_brasileira(monkeypatch):
    import datetime,sqlite3
    import routes.api as api
    monkeypatch.setattr(api,'hoje_br',lambda:datetime.date(2026,9,18))
    with sqlite3.connect(':memory:') as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('CREATE TABLE obras(nome,status,data_fim)')
        conn.execute("INSERT INTO obras VALUES ('Obra fictícia','Em Andamento','2026-09-20')")
        assert api._notif_obras(conn)[0]['msg']=="Obra 'Obra fictícia' vence em 20/09/2026"


def test_preco_no_formulario_brasileiro_nao_arredonda_ao_reabrir(client):
    conn=db.get_conn()
    try:
        eid=db.insert_estoque(conn,{'produto':'Preço com precisão','quantidade':2,'preco_unit':'0,00125','unidade':'UN'})
    finally: conn.close()
    html=client.get(f'/estoque/editar/{eid}').get_data(as_text=True)
    assert 'value="0,00125"' in html
    resposta=post_form(client,f'/estoque/editar/{eid}',data={
        'produto':'Preço com precisão','preco_unit':'0,00125','unidade':'UN','tipo_item':'Estoque'})
    assert resposta.status_code==302
    conn=db.get_conn()
    try: assert db.get_estoque_item(conn,eid)['preco_unit']==0.00125
    finally: conn.close()


def test_total_da_tela_corresponde_a_soma_das_linhas_exportadas(client):
    from flask import template_rendered
    from services.exportacoes import linha_estoque
    conn = db.get_conn()
    try:
        for nome in ('A', 'B'):
            db.insert_estoque(conn, {'produto': f'Arredondamento conferido {nome}',
                                    'quantidade': 1, 'preco_unit': '0,005'})
    finally:
        conn.close()
    contextos = []
    def capturar(sender, template, context, **extra):
        if template.name == 'estoque.html':
            contextos.append(context)
    with template_rendered.connected_to(capturar, client.application):
        resposta = client.get('/estoque?filtro=Arredondamento+conferido')
    assert resposta.status_code == 200
    contexto = contextos[0]
    assert len(contexto['items']) == 2
    assert float(contexto['valor_total']) == 0.02
    assert [float(item['total_conferido']) for item in contexto['items']] == [0.01, 0.01]
    assert sum(linha_estoque(item, financeiro=True)[7] for item in contexto['items']) == 0.02
