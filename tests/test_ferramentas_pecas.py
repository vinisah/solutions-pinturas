from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
import json

import pytest
import database as db
from exceptions import ValidationError
from services.ferramentas_pecas import destinar, reavaliar, ensure_schema
from services.manutencoes import abrir, concluir, versao_conclusao
from services.regularizacao_movimentacoes import conferencia, regularizar
from tests.forms import form_data


DESTINO = {'local_armazenamento':'Depósito — peças', 'justificativa':'Motor sem recuperação', 'confirmado':'1'}
CONCLUSAO = {**DESTINO, 'resultado':'Para peças', 'descricao':'Motor sem recuperação', 'responsavel':'Oficina de teste', 'custo':'25,50'}


def nova(conn):
    db.insert_categoria_ferramenta(conn, 'Parafusadeira de teste')
    return db.insert_ferramenta(conn, {'tipo':'Parafusadeira de teste','local':'Depósito'})


def destinar_agora(conn, fid, **kwargs):
    return destinar(conn,fid,DESTINO,quem='Conferente',versao=db.get_ferramenta(conn,fid)['versao'],**kwargs)


def test_devolucao_manutencao_sem_conserto_preserva_cadastro_e_historico(conn):
    fid = nova(conn)
    mov = db.insert_movimentacao(conn, {'ferramenta_id':fid,'destino':'Obra'})
    db.concluir_movimentacao(conn,mov,quem='Recebedor')
    original = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?',(mov,)).fetchone())
    mid = abrir(conn, {'ferramenta_id':fid})
    versao = versao_conclusao(conn,mid)
    assert concluir(conn,mid,CONCLUSAO,quem='Conferente',versao=versao,chave='conclusao-pecas')
    ferramenta = db.get_ferramenta(conn,fid)
    manutencao = db.get_manutencao(conn,mid)
    assert ferramenta['status']=='Para peças' and ferramenta['local']==DESTINO['local_armazenamento']
    assert ferramenta['responsavel_id'] is None and ferramenta['numero_tipo']==1
    assert manutencao['status']=='Concluida' and manutencao['resultado']=='Para peças'
    assert manutencao['custo']==25.5 and manutencao['concluido_por']=='Conferente'
    assert dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?',(mov,)).fetchone()) == original
    assert not db.get_lotes(conn,status='Ativa',limit=None)
    assert not db.get_ferramentas(conn,status='Disponível')
    assert db.get_dashboard_stats(conn)['ferramentas_para_pecas']==1
    assert db.get_dashboard_manutencao(conn)['custo_total']==25.5
    event = dict(conn.execute('SELECT * FROM ferramenta_pecas_eventos').fetchone())
    assert event['manutencao_ref_id']==mid and event['usuario']=='Conferente'
    assert json.loads(event['antes_json'])['status']=='Manutenção'
    assert json.loads(event['depois_json'])['status']=='Para peças'
    assert any(r['tipo_reg']=='Destinada para peças' for r in db.get_ferramenta_historico(conn,fid))
    assert concluir(conn,mid,{**CONCLUSAO,'resultado':'Reparada'},quem='Outro')
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'


def test_destinacao_posterior_nao_reescreve_manutencao_encerrada(conn):
    fid=nova(conn); mid=abrir(conn,{'ferramenta_id':fid})
    concluir(conn,mid,{**CONCLUSAO,'resultado':'Reparada'})
    original=dict(conn.execute('SELECT * FROM manutencoes WHERE id=?',(mid,)).fetchone())
    destinar_agora(conn,fid)
    assert dict(conn.execute('SELECT * FROM manutencoes WHERE id=?',(mid,)).fetchone())==original
    assert conn.execute('SELECT COUNT(*) FROM movimentacoes').fetchone()[0]==0


@pytest.mark.parametrize('alteracoes', [
    {'local_armazenamento':''}, {'local_armazenamento':'x'*201},
    {'justificativa':''}, {'justificativa':'x'*1001}, {'confirmado':''},
])
def test_destinacao_invalida_nao_muda_ferramenta(conn,alteracoes):
    fid=nova(conn)
    with pytest.raises(ValidationError):
        destinar(conn,fid,{**DESTINO,**alteracoes},quem='Conferente',versao=0)
    assert db.get_ferramenta(conn,fid)['status']=='Disponível'
    assert conn.execute('SELECT COUNT(*) FROM ferramenta_pecas_eventos').fetchone()[0]==0


@pytest.mark.parametrize('status', ['Ativa',None,'Legado'])
def test_movimentacao_pendente_impede_destinacao_mesmo_cadastro_inconsistente(conn,status):
    fid=nova(conn)
    conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,origem,destino,data) VALUES (?,?,'Depósito','Obra','2026-10-09')",(fid,status)); conn.commit()
    with pytest.raises(ValidationError,match='retirada ativa'):
        destinar_agora(conn,fid)
    assert db.get_ferramenta(conn,fid)['status']=='Disponível'


def test_destinacao_com_manutencao_aberta_exige_conclusao(conn):
    fid=nova(conn); abrir(conn,{'ferramenta_id':fid})
    with pytest.raises(ValidationError,match='Conclua'):
        destinar_agora(conn,fid)


@pytest.mark.parametrize('alteracoes', [{'resultado':'Outra'}, {'local_armazenamento':''}, {'confirmado':''}, {'custo':'NaN'}])
def test_conclusao_invalida_nao_encerra_manutencao(conn,alteracoes):
    fid=nova(conn); mid=abrir(conn,{'ferramenta_id':fid})
    with pytest.raises(ValidationError):
        concluir(conn,mid,{**CONCLUSAO,**alteracoes},quem='Conferente')
    assert db.get_manutencao(conn,mid)['status']=='Em Manutenção'
    assert db.get_ferramenta(conn,fid)['status']=='Manutenção'
    assert conn.execute('SELECT COUNT(*) FROM ferramenta_pecas_eventos').fetchone()[0]==0


def test_formulario_desatualizado_nao_encerra_servico(conn):
    fid=nova(conn); mid=abrir(conn,{'ferramenta_id':fid}); versao=versao_conclusao(conn,mid)
    conn.execute('UPDATE ferramentas SET observacoes=? WHERE id=?',('Conferido depois',fid)); conn.commit()
    with pytest.raises(ValidationError,match='mudou'):
        concluir(conn,mid,CONCLUSAO,quem='Conferente',versao=versao)
    assert db.get_manutencao(conn,mid)['status']=='Em Manutenção'


def test_para_pecas_bloqueia_retirada_edicao_de_status_e_manutencao_comum(conn):
    fid=nova(conn); destinar_agora(conn,fid)
    with pytest.raises(ValidationError): db.insert_movimentacao(conn,{'ferramenta_id':fid,'destino':'Obra'})
    with pytest.raises(ValidationError): db.update_ferramenta(conn,fid,{'status':'Disponível'})
    with pytest.raises(ValidationError): abrir(conn,{'ferramenta_id':fid})
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'


def test_devolucao_legada_nao_libera_nem_muda_local_para_pecas(conn):
    fid=nova(conn); destinar_agora(conn,fid)
    mid=conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,origem,destino,data) VALUES (?,'Ativa','Outro depósito','Obra','2026-10-09')",(fid,)).lastrowid
    conn.commit(); db.concluir_movimentacao(conn,mid)
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'
    assert db.get_ferramenta(conn,fid)['local']==DESTINO['local_armazenamento']


@pytest.mark.parametrize('situacao',['Concluída','Ativa'])
def test_regularizacao_legada_preserva_bloqueio(conn,situacao):
    fid=nova(conn); destinar_agora(conn,fid)
    mid=conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,origem,destino,data) VALUES (?,NULL,'Depósito','Obra','2026-10-09')",(fid,)).lastrowid
    conn.commit(); estado=conferencia(conn,mid)
    dados={'situacao':situacao,'justificativa':'Conferência de registro antigo','confirmado':'1','sem_data':'1' if situacao=='Concluída' else ''}
    assert not estado['pode_disponibilizar']
    if situacao=='Ativa':
        with pytest.raises(ValidationError): regularizar(conn,mid,dados,quem='Conferente',versao=estado['versao'])
    else: regularizar(conn,mid,dados,quem='Conferente',versao=estado['versao'])
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'


def test_reavaliacao_abre_manutencao_e_reenvio_antigo_nao_libera(conn):
    fid=nova(conn); original=abrir(conn,{'ferramenta_id':fid})
    concluir(conn,original,CONCLUSAO,quem='Conferente')
    resultado=reavaliar(conn,fid,DESTINO,quem='Admin',versao=db.get_ferramenta(conn,fid)['versao'])
    assert db.get_ferramenta(conn,fid)['status']=='Manutenção'
    assert db.get_manutencao(conn,resultado['manutencao_id'])['status']=='Em Manutenção'
    concluir(conn,original,{**CONCLUSAO,'resultado':'Reparada'})
    assert db.get_ferramenta(conn,fid)['status']=='Manutenção'
    concluir(conn,resultado['manutencao_id'],{**CONCLUSAO,'resultado':'Reparada'},quem='Admin')
    assert db.get_ferramenta(conn,fid)['status']=='Disponível'
    assert conn.execute('SELECT COUNT(*) FROM ferramenta_pecas_eventos').fetchone()[0]==2


def test_duplo_envio_destina_uma_vez(conn):
    fid=nova(conn); versao=db.get_ferramenta(conn,fid)['versao']; barrier=Barrier(2)
    def enviar():
        with closing(db.get_conn()) as connection:
            barrier.wait(timeout=10)
            return destinar(connection,fid,DESTINO,quem='Conferente',versao=versao,chave='duplo-envio')
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _:enviar(),range(2)))==[{'status':'Para peças'}]*2
    assert conn.execute('SELECT COUNT(*) FROM ferramenta_pecas_eventos').fetchone()[0]==1


def test_restauracao_da_lixeira_conserva_para_pecas(conn):
    fid=nova(conn); destinar_agora(conn,fid); db.delete_ferramenta(conn,fid,quem='Admin')
    lid=conn.execute("SELECT id FROM lixeira WHERE tipo='ferramenta' AND ref_id=?",(fid,)).fetchone()[0]
    assert db.restaurar_lixeira(conn,lid)==('ferramenta',fid)
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'
    assert db.get_ferramenta_historico(conn,fid)[0]['status']=='Para peças'


def test_migracao_idempotente_nao_presume_resultado_antigo(conn):
    fid=nova(conn)
    mid=conn.execute("INSERT INTO manutencoes(ferramenta_id,status,descricao,custo) VALUES (?,'Concluida','Diagnóstico antigo',15)",(fid,)).lastrowid
    antes=dict(conn.execute('SELECT * FROM manutencoes WHERE id=?',(mid,)).fetchone())
    ensure_schema(conn,db._add_column_if_missing); ensure_schema(conn,db._add_column_if_missing)
    assert dict(conn.execute('SELECT * FROM manutencoes WHERE id=?',(mid,)).fetchone())==antes
    assert antes['resultado'] is None


def test_formulario_conclui_para_pecas_e_listagem_exclui_das_retiradas(client):
    with closing(db.get_conn()) as conn:
        fid=nova(conn); mid=abrir(conn,{'ferramenta_id':fid})
    url=f'/manutencoes/{mid}/concluir'
    dados=form_data(client,url,CONCLUSAO)
    response=client.post(url,data=dados,follow_redirects=True)
    assert response.status_code==200 and 'Sem conserto — para peças' in response.get_data(as_text=True)
    with closing(db.get_conn()) as conn:
        assert db.get_ferramenta(conn,fid)['status']=='Para peças'
    html=client.get('/ferramentas',query_string={'status':'Para peças'}).get_data(as_text=True)
    assert 'Parafusadeira de teste 1' in html and 'Detalhes de peças' in html
    retirada=client.get('/movimentacoes/nova').get_data(as_text=True)
    assert 'Parafusadeira de teste 1' not in retirada
    assert 'Parafusadeira de teste 1' not in client.get('/movimentacoes').get_data(as_text=True)
    details=client.get(f'/ferramentas/{fid}/pecas').get_data(as_text=True)
    assert 'Motor sem recuperação' in details and 'Depósito — peças' in details


@pytest.mark.parametrize('campo',['operacao_token','versao','resultado'])
def test_formulario_incompleto_nao_libera_ferramenta(client,campo):
    with closing(db.get_conn()) as conn:
        fid=nova(conn); mid=abrir(conn,{'ferramenta_id':fid})
    url=f'/manutencoes/{mid}/concluir'; dados=form_data(client,url,{**CONCLUSAO,'resultado':'Reparada'})
    dados.pop(campo,None); client.post(url,data=dados)
    with closing(db.get_conn()) as conn:
        assert db.get_ferramenta(conn,fid)['status']=='Manutenção'
        assert db.get_manutencao(conn,mid)['status']=='Em Manutenção'


def test_leitor_consulta_sem_destinar_ou_reavaliar(client_viewer):
    client,csrf=client_viewer
    with closing(db.get_conn()) as conn:
        fid=nova(conn); destinar_agora(conn,fid)
    response=client.get(f'/ferramentas/{fid}/pecas')
    assert response.status_code==200 and 'Iniciar reavaliação' not in response.get_data(as_text=True)
    for acao in ('destinar-pecas','reavaliar'):
        client.post(f'/ferramentas/{fid}/{acao}',data={**DESTINO,'csrf_token':csrf,'versao':'1'})
    with closing(db.get_conn()) as conn:
        assert db.get_ferramenta(conn,fid)['status']=='Para peças'
        assert conn.execute('SELECT COUNT(*) FROM manutencoes').fetchone()[0]==0


def test_formulario_destinacao_e_reavaliacao_admin(client):
    with closing(db.get_conn()) as conn: fid=nova(conn)
    assert 'Destinar para peças</a>' in client.get('/ferramentas').get_data(as_text=True)
    url=f'/ferramentas/{fid}/destinar-pecas'
    dados=form_data(client,url,DESTINO)
    assert client.post(url,data=dados).status_code==302
    assert client.post(url,data=dados).status_code==302
    assert 'Iniciar reavaliação</a>' in client.get(f'/ferramentas/{fid}/pecas').get_data(as_text=True)
    url=f'/ferramentas/{fid}/reavaliar'
    assert client.post(url,data=form_data(client,url,DESTINO)).status_code==302
    with closing(db.get_conn()) as conn:
        assert db.get_ferramenta(conn,fid)['status']=='Manutenção'
        assert conn.execute('SELECT COUNT(*) FROM manutencoes').fetchone()[0]==1
        assert conn.execute('SELECT COUNT(*) FROM ferramenta_pecas_eventos').fetchone()[0]==2


def test_operador_de_ferramentas_destina_mas_nao_reavalia(client_user):
    client,_,_=client_user
    with closing(db.get_conn()) as conn:
        fid=nova(conn)
        conn.execute("UPDATE usuarios SET perm_ferramentas=1 WHERE username='comum'"); conn.commit()
    url=f'/ferramentas/{fid}/destinar-pecas'
    assert client.post(url,data=form_data(client,url,DESTINO)).status_code==302
    assert 'Iniciar reavaliação' not in client.get(f'/ferramentas/{fid}/pecas').get_data(as_text=True)
    client.post(f'/ferramentas/{fid}/reavaliar',data=form_data(client,url,DESTINO))
    with closing(db.get_conn()) as conn:
        assert db.get_ferramenta(conn,fid)['status']=='Para peças'
        assert conn.execute('SELECT COUNT(*) FROM manutencoes').fetchone()[0]==0


def test_destinacao_sem_csrf_e_texto_html_nao_executam(client):
    with closing(db.get_conn()) as conn: fid=nova(conn)
    url=f'/ferramentas/{fid}/destinar-pecas'
    dados=form_data(client,url,{**DESTINO,'justificativa':'<script>alert(1)</script>'})
    sem_csrf={k:v for k,v in dados.items() if k!='csrf_token'}
    client.post(url,data=sem_csrf)
    with closing(db.get_conn()) as conn: assert db.get_ferramenta(conn,fid)['status']=='Disponível'
    assert client.post(url,data=dados).status_code==302
    html=client.get(f'/ferramentas/{fid}/pecas').get_data(as_text=True)
    assert '<script>alert(1)</script>' not in html and '&lt;script&gt;alert(1)&lt;/script&gt;' in html


def test_formulario_antigo_destinacao_nao_sobrescreve_nova_retirada(conn):
    fid=nova(conn); versao=db.get_ferramenta(conn,fid)['versao']
    db.insert_movimentacao(conn,{'ferramenta_id':fid,'destino':'Obra'})
    with pytest.raises(ValidationError): destinar(conn,fid,DESTINO,quem='Conferente',versao=versao)
    assert db.get_ferramenta(conn,fid)['status']=='Em Uso'


def test_correcao_de_movimento_antigo_nao_disponibiliza_pecas(conn):
    from services.movimentacoes import editar_lote
    from tests.test_editar_lote import _seed_lote
    fid=nova(conn); lote,movimentos=_seed_lote(conn,[fid])
    conn.execute("UPDATE ferramentas SET status='Para peças',local='Peças' WHERE id=?",(fid,)); conn.commit()
    editar_lote(conn,lote,[],[movimentos[fid]],'Admin',pode_corrigir=True,justificativa='Saída antiga registrada por engano')
    assert db.get_ferramenta(conn,fid)['status']=='Para peças'


def test_falha_de_auditoria_reverte_destinacao_inteira(conn):
    fid=nova(conn)
    conn.execute("CREATE TRIGGER falha_evento BEFORE INSERT ON ferramenta_pecas_eventos BEGIN SELECT RAISE(ABORT,'Falha simulada'); END"); conn.commit()
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError): destinar_agora(conn,fid)
    assert db.get_ferramenta(conn,fid)['status']=='Disponível'
