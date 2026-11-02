"""Entrega inteira, histórico, fotos privadas, comprovantes e devoluções avaliadas."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import re
import sqlite3
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage, MultiDict
import database as db
from exceptions import ValidationError
from services import epi, arquivos_epi


def setup(conn):
    fid = conn.execute("INSERT INTO funcionarios(nome,funcao,status) VALUES ('Pessoa EPI','Pintor','Ativo')").lastrowid
    conn.commit()
    ids = [db.insert_estoque(conn, {'produto': nome, 'tipo_item':'EPI','ca':str(12001+n),
        'unidade':'Par' if n==0 else 'UN','quantidade':10,'estoque_min':3,
        'epi_grupo':'Proteção das mãos' if n==0 else 'Proteção dos olhos',
        'tamanho':'M' if n==0 else '', 'preco_unit':123.45}) for n,nome in enumerate(['Luva EPI','Óculos EPI'])]
    return fid,ids


def selection(conn, ids, quantity=2):
    return [{'id':str(i),'quantidade':str(quantity),'versao':str(db.get_estoque_item(conn,i)['versao'])} for i in ids]


def deliver(conn, fid, ids, key='one', quantity=2):
    return epi.entregar(conn,str(fid),selection(conn,ids,quantity),'Entrega inicial','', 'Operador',chave=key)


def picture(ext='png'):
    data=BytesIO()
    Image.new('RGB',(160,120),(70,100,50)).save(data,format='PNG')
    data.seek(0)
    return FileStorage(data,filename='foto.'+ext)


def test_entrega_atomica_reenvio_e_snapshot(conn_clean):
    c=conn_clean;fid,ids=setup(c); sel=selection(c,ids)
    before=[tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos')]
    eid=epi.entregar(c,str(fid),sel,'Entrega inicial','', 'Operador',chave='lote')
    assert epi.entregar(c,str(fid),sel,'Entrega inicial','', 'Operador',chave='lote')==eid
    assert [db.get_estoque_item(c,i)['quantidade'] for i in ids]==[8,8]
    assert [tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos ORDER BY id')][:len(before)]==before
    e=epi.obter_entrega(c,f'e{eid}')
    assert len(e['itens'])==2 and e['documento_status']=='Pendente'
    assert next(i for i in e['itens'] if i['estoque_id']==ids[0])['item_tamanho']=='M'
    c.execute("UPDATE estoque SET produto='Nome novo',ca='9999' WHERE id=?",(ids[0],));c.commit()
    assert next(i for i in epi.obter_entrega(c,f'e{eid}')['itens'] if i['estoque_id']==ids[0])['produto']=='Luva EPI'


def test_falha_no_segundo_item_desfaz_primeiro(conn_clean,monkeypatch):
    c=conn_clean;fid,ids=setup(c);original=epi.movimentar;calls=[]
    def fail(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs) if len(calls)==1 else (False,'Falha no segundo item')
    monkeypatch.setattr(epi,'movimentar',fail)
    with pytest.raises(ValidationError):deliver(c,fid,ids)
    assert [db.get_estoque_item(c,i)['quantidade'] for i in ids]==[10,10]
    assert c.execute('SELECT COUNT(*) FROM epi_entregas').fetchone()[0]==0
    assert c.execute("SELECT COUNT(*) FROM estoque_movimentos WHERE tipo='Saída'").fetchone()[0]==0


@pytest.mark.parametrize('bad',['0','-1','11','1.5','NaN','Infinity','abc'])
def test_quantidades_invalidas_nao_descontam(conn_clean,bad):
    c=conn_clean;fid,ids=setup(c)
    with pytest.raises(ValidationError):deliver(c,fid,ids,quantity=bad)
    assert db.get_estoque_item(c,ids[0])['quantidade']==10


def test_versao_funcionario_ca_e_duplicacao(conn_clean):
    c=conn_clean;fid,ids=setup(c);s=selection(c,ids)
    c.execute('UPDATE estoque SET quantidade=9 WHERE id=?',(ids[0],));c.commit()
    with pytest.raises(ValidationError,match='alterado'):epi.entregar(c,fid,s,'Entrega inicial','','O',chave='stale')
    s=selection(c,[ids[0]])*2
    with pytest.raises(ValidationError,match='mais de uma'):epi.entregar(c,fid,s,'Entrega inicial','','O',chave='dup')
    c.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?",(fid,));c.commit()
    with pytest.raises(ValidationError,match='ativo'):deliver(c,fid,ids)
    c.execute("UPDATE funcionarios SET status='Ativo' WHERE id=?",(fid,))
    c.execute("UPDATE estoque SET ca='' WHERE id=?",(ids[0],));c.commit()
    with pytest.raises(ValidationError,match='CA'):deliver(c,fid,ids)


def test_duas_entregas_concorrentes_nao_usam_saldo_antigo(conn_clean):
    c=conn_clean;fid,ids=setup(c);sel=selection(c,ids,7)
    def worker(key):
        with closing(db.get_conn()) as other:
            try: return epi.entregar(other,fid,sel,'Entrega inicial','','O',chave=key)
            except ValidationError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(worker,['a','b']))
    assert sum(r is not None for r in results)==1
    assert [db.get_estoque_item(c,i)['quantidade'] for i in ids]==[3,3]


def test_legado_nao_reagrupa_nem_muda_historico(conn_clean):
    c=conn_clean;fid,ids=setup(c)
    for i in ids:assert db.registrar_saida_estoque(c,i,1,'Entrega','Antiga','O',funcionario_id=fid)[0]
    before=[tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos')]
    es=epi.entregas(c)
    assert len(es)==2 and all(not e['novo'] and e['documento_status']=='Não informado' for e in es)
    db.delete_estoque(c,ids[0],'O')
    assert len(epi.entregas(c))==2
    assert [tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos')][:len(before)]==before


def test_devolucao_recebida_nao_aumenta_saldo_e_limita_repeticao(conn_clean):
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,ids,quantity=3);ref=f'e{eid}';mid=epi.obter_entrega(c,ref)['itens'][0]['id']
    did=epi.devolver(c,ref,mid,'2','Item recebido','O',chave='d1')
    assert epi.devolver(c,ref,mid,'2','Item recebido','O',chave='d1')==did
    assert [db.get_estoque_item(c,i)['quantidade'] for i in ids]==[7,7]
    with pytest.raises(ValidationError,match='supera'):epi.devolver(c,ref,mid,'2','Item recebido','O',chave='d2')
    assert epi.devolucoes(c)[0]['estado']=='A conferir'


@pytest.mark.parametrize('destino,saldo',[('Reintegrado',9),('Descartado',7)])
def test_avaliacao_credita_uma_vez_ou_descarta(conn_clean,destino,saldo):
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,[ids[0]],quantity=3);ref=f'e{eid}'
    mid=epi.obter_entrega(c,ref)['itens'][0]['id'];did=epi.devolver(c,ref,mid,2,'Condição conferida','O',chave='d')
    for _ in range(2):epi.avaliar_devolucao(c,did,destino,'Inspeção registrada pelo responsável','A',chave='a')
    assert db.get_estoque_item(c,ids[0])['quantidade']==saldo
    with pytest.raises(ValidationError,match='já avaliada'):epi.avaliar_devolucao(c,did,destino,'Outra avaliação','A',chave='b')


def test_ca_alterado_impede_reentrada(conn_clean):
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,[ids[0]]);ref=f'e{eid}'
    did=epi.devolver(c,ref,epi.obter_entrega(c,ref)['itens'][0]['id'],1,'Conferir modelo','O',chave='d')
    c.execute("UPDATE estoque SET ca='999' WHERE id=?",(ids[0],));c.commit()
    with pytest.raises(ValidationError,match='diferem'):epi.avaliar_devolucao(c,did,'Reintegrado','Apto para entrega','A',chave='a')
    assert db.get_estoque_item(c,ids[0])['quantidade']==8
    assert epi.devolucoes(c)[0]['estado']=='A conferir'


def test_foto_normalizada_preserva_saldo_reenvio_e_versao(conn_clean,tmp_path):
    c=conn_clean;fid,ids=setup(c);blob,ext,mime=arquivos_epi.preparar(picture(),foto=True)
    assert ext=='.jpg' and mime=='image/jpeg' and blob.startswith(b'\xff\xd8')
    aid=arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'A',estoque_id=ids[0],versao='0',chave='f')
    assert arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'A',estoque_id=ids[0],versao='0',chave='f')==aid
    assert len(list(tmp_path.iterdir()))==1 and db.get_estoque_item(c,ids[0])['quantidade']==10
    with pytest.raises(ValidationError,match='alterado'):arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'A',estoque_id=ids[0],versao='0',chave='g')
    assert len(list(tmp_path.iterdir()))==1


@pytest.mark.parametrize('filename,blob',[('bad.jpg',b'not an image'),('bad.svg',b'<svg/>'),('bad.pdf',b'%PDF-1.7 invalid'),('bad.png',b'')])
def test_arquivos_invalidos(filename,blob):
    with pytest.raises(ValidationError):arquivos_epi.preparar(FileStorage(BytesIO(blob),filename=filename),foto=filename!='bad.pdf')


def test_armazenamento_falhou_desfaz_referencia(conn_clean,tmp_path,monkeypatch):
    c=conn_clean;fid,ids=setup(c);blob,ext,mime=arquivos_epi.preparar(picture(),foto=True)
    def fail(*a,**kw):raise OSError('disk')
    monkeypatch.setattr(arquivos_epi.os,'fsync',fail)
    with pytest.raises(OSError):arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'A',estoque_id=ids[0],versao=0,chave='f')
    assert c.execute('SELECT COUNT(*) FROM epi_arquivos').fetchone()[0]==0
    assert db.get_estoque_item(c,ids[0])['versao']==0 and not list(tmp_path.iterdir())


def test_comprovantes_preservam_versoes_e_exigem_motivo(conn_clean,tmp_path):
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,ids);ref=f'e{eid}'
    blob,ext,mime=arquivos_epi.preparar(picture())
    a=arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'O',ref=ref,chave='a')
    with pytest.raises(ValidationError,match='substituição'):arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'O',ref=ref,chave='b')
    b=arquivos_epi.anexar(c,tmp_path,blob,ext,mime,'O',ref=ref,motivo='Imagem mais legível',chave='c')
    assert b!=a and len(list(tmp_path.iterdir()))==2
    assert epi.obter_entrega(c,ref)['arquivo']['versoes']==2
    assert epi.obter_entrega(c,ref)['documento_status']=='Anexado'


def token(client,path):
    from app import app
    from flask import session
    from formularios import token_operacao
    with client.session_transaction() as sess:user=dict(sess)
    with app.test_request_context(path):
        session.update(user)
        return {'csrf_token':user['csrf_token'],'operacao_token':token_operacao()}


def test_fluxo_http_revisao_editar_confirmar_foto_e_documento(client,tmp_path,monkeypatch):
    from routes import epi as routes
    monkeypatch.setattr(routes,'_pasta',lambda:tmp_path)
    with closing(db.get_conn()) as c:fid,ids=setup(c)
    url='/epi/entregas/nova'
    data=MultiDict(token(client,url))
    for k,v in [('etapa','revisar'),('funcionario_id',str(fid)),('motivo','Entrega inicial'),('observacoes','')]:data.add(k,v)
    for i in ids:
        for k,v in [('item_id',str(i)),('quantidade','2'),('versao','0')]:data.add(k,v)
    r=client.post(url,data=data)
    assert r.status_code==200 and b'Confirmar entrega' in r.data
    data['etapa']='confirmar';data['editar']='1'
    assert client.post(url,data=data).status_code==200
    with closing(db.get_conn()) as c:assert c.execute('SELECT COUNT(*) FROM epi_entregas').fetchone()[0]==0
    data.pop('editar')
    r=client.post(url,data=data);assert r.status_code==302
    detail=r.headers['Location'];ref=detail.rsplit('/',1)[-1]
    for path in ['/estoque/epis','/estoque/epis?aba=pessoas','/estoque/epis?aba=entregas','/estoque/epis?aba=devolucoes',f'/epi/item/{ids[0]}',detail,f'/epi/ficha/{fid}']:
        assert client.get(path).status_code==200,path
    assert client.get(detail+'/pdf').data.startswith(b'%PDF')
    for _ in range(2):assert client.post(url,data=data).headers['Location']==detail
    p=f'/epi/item/{ids[0]}/foto';photo=picture()
    r=client.post(p,data={**token(client,p),'versao':'1','foto':(photo.stream,'foto.png')},content_type='multipart/form-data')
    assert r.status_code==302
    with closing(db.get_conn()) as c:
        aid=epi.fotos(c)[ids[0]]
        assert db.get_estoque_item(c,ids[0])['quantidade']==8
    file=client.get(f'/epi/arquivo/{aid}');assert file.status_code==200 and file.mimetype=='image/jpeg'
    assert 'no-store' in file.headers['Cache-Control']
    p=detail+'/comprovante';photo=picture()
    client.post(p,data={**token(client,p),'comprovante':(photo.stream,'assinado.png'),'conferido':'1'},content_type='multipart/form-data')
    with closing(db.get_conn()) as c:aid=epi.obter_entrega(c,ref)['arquivo']['arquivo_id']
    assert 'attachment' in client.get(f'/epi/arquivo/{aid}').headers['Content-Disposition']


@pytest.mark.parametrize('grants,photo_ok,delivery_ok,assessment_ok',[
    (['estoque.ver'],False,False,False),(['estoque.gerenciar'],True,False,False),
    (['estoque.operar'],False,True,False),(['estoque.ajustar'],False,True,True)])
def test_perfis_sem_ampliar_permissoes(client,grants,photo_ok,delivery_ok,assessment_ok):
    from permissoes import serializar
    with client.session_transaction() as s:uid=s['user_id']
    with closing(db.get_conn()) as c:
        fid,ids=setup(c);eid=deliver(c,fid,ids);ref=f'e{eid}'
        did=epi.devolver(c,ref,epi.obter_entrega(c,ref)['itens'][0]['id'],1,'Conferir item','O',chave='d')
        c.execute("UPDATE usuarios SET role='user',permissoes_json=? WHERE id=?",(serializar(grants),uid));c.commit()
    item=client.get(f'/epi/item/{ids[0]}').get_data(as_text=True)
    assert ('Salvar foto' in item)==photo_ok
    assert (client.get('/epi/entregas/nova').status_code==200)==delivery_ok
    assert (client.get(f'/epi/devolucoes/{did}/avaliar').status_code==200)==assessment_ok
    if not photo_ok:
        p=f'/epi/item/{ids[0]}/foto'
        assert client.post(p,data=token(client,p)).status_code==302
    assert 'R$ 123,45' not in item


def test_fotos_nao_publicas_e_ref_invalida(client_anon):
    assert client_anon.get('/epi/arquivo/1').status_code==302
    assert client_anon.get('/epi/entregas/e1').status_code==302


def test_retencao_aplica_a_comprovantes_e_entregas(conn_clean):
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,ids);ref=f'e{eid}'
    db.delete_funcionario(c,fid,'O')
    assert epi.obter_entrega(c,ref)['nome']=='Pessoa EPI'
    c.execute("UPDATE funcionarios SET reter_ate='2000-01-01' WHERE id=?",(fid,));c.commit()
    with pytest.raises(ValidationError):epi.obter_entrega(c,ref)


def test_backup_preserva_foto_comprovante_e_rejeita_ausencia(conn_clean,tmp_path):
    from services.backup import criar_pacote, restaurar_pacote
    c=conn_clean;fid,ids=setup(c);eid=deliver(c,fid,ids)
    uploads=tmp_path/'uploads';pasta=uploads/'epi'
    blob,ext,mime=arquivos_epi.preparar(picture(),foto=True)
    arquivos_epi.anexar(c,pasta,blob,ext,mime,'O',estoque_id=ids[0],versao=1,chave='foto')
    arquivos_epi.anexar(c,pasta,blob,ext,mime,'O',ref=f'e{eid}',chave='doc')
    pacote=criar_pacote(db.DB_PATH,uploads,tmp_path/'backup.zip')
    destino=restaurar_pacote(pacote,tmp_path/'recuperado')
    assert len(list((destino/'uploads'/'epi').iterdir()))==2
    with sqlite3.connect(destino/'data.db') as other:
        assert other.execute('SELECT COUNT(*) FROM epi_arquivos').fetchone()[0]==2
    next(pasta.iterdir()).unlink()
    with pytest.raises(ValueError,match='arquivo de EPI'):criar_pacote(db.DB_PATH,uploads,tmp_path/'incompleto.zip')
