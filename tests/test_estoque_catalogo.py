"""Cadastro detalhado: fotos privadas, integridade, reenvios e busca."""
from io import BytesIO
from contextlib import closing
from pathlib import Path
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage
import database as db
from exceptions import ValidationError
from services import fotos_estoque
from services.consulta_estoque import listar
from tests.forms import post_form, form_data


def picture():
    data = BytesIO()
    im = Image.new('RGB', (90, 70), '#eeb527')
    im.save(data, format='PNG')
    data.seek(0)
    return data


def blob():
    return fotos_estoque.preparar(FileStorage(picture(), filename='material.png'))


def dados(**extra):
    return dict(produto='Tinta catálogo', marca='Suvinil', modelo='Toque de Seda',
                codigo_interno='tin-001', codigo_barras='00123456789', localizacao='Prateleira A2',
                especificacoes='Branco neve · lata de 18 L', quantidade=4, unidade='UN',
                preco_unit=123.45, **extra)


def test_campos_foto_reenvio_saldo_e_busca(conn_clean, tmp_path):
    c = conn_clean; photo = blob()
    eid = db.insert_estoque(c, dados(), chave='criar-foto', foto=photo, pasta_fotos=tmp_path)
    assert db.insert_estoque(c, dados(), chave='criar-foto', foto=photo, pasta_fotos=tmp_path) == eid
    item = db.get_estoque_item(c, eid)
    assert item['codigo_interno'] == 'TIN-001' and item['codigo_barras'] == '00123456789'
    assert item['quantidade'] == 4 and len(list(tmp_path.iterdir())) == 1
    assert (tmp_path / item['foto_arquivo']).read_bytes().startswith(b'\xff\xd8')
    for query in ['suvinil', 'suvnil', 'TIN-001', '00123456789', 'prateleira', 'seda', 'branco neve']:
        assert [r['id'] for r in listar(c, 'Estoque', query)['items']] == [eid]
    assert c.execute('SELECT ref_id FROM busca_idx WHERE busca_idx MATCH ?', ('"suvinil"',)).fetchone()[0] == eid


def test_edicao_foto_respeita_versao_saldo_e_reenvio(conn_clean, tmp_path):
    c = conn_clean; eid = db.insert_estoque(c, dados()); old = db.get_estoque_item(c, eid)
    photo = blob()
    for _ in range(2):
        db.update_estoque(c, eid, {'marca':'Atlas'}, versao=old['versao'], chave='foto-edit', foto=photo, pasta_fotos=tmp_path)
    item = db.get_estoque_item(c, eid)
    assert item['marca'] == 'Atlas' and item['quantidade'] == 4 and item['versao'] > old['versao']
    assert len(list(tmp_path.iterdir())) == 1
    with pytest.raises(ValidationError, match='alterado'):
        db.update_estoque(c, eid, {}, versao=old['versao'], foto=photo, pasta_fotos=tmp_path)
    assert len(list(tmp_path.iterdir())) == 1
    before = c.execute('SELECT COUNT(*) FROM estoque_movimentos').fetchone()[0]
    db.update_estoque(c, eid, {}, versao=item['versao'], remover_foto=True)
    assert db.get_estoque_item(c, eid)['foto_arquivo'] == ''
    assert c.execute('SELECT COUNT(*) FROM estoque_movimentos').fetchone()[0] == before + 1


def test_falha_arquivo_desfaz_cadastro(conn_clean, tmp_path, monkeypatch):
    photo = blob()
    def fail(*a): raise OSError('falha simulada')
    monkeypatch.setattr(fotos_estoque.os, 'fsync', fail)
    with pytest.raises(OSError): db.insert_estoque(conn_clean, dados(), foto=photo, pasta_fotos=tmp_path)
    assert conn_clean.execute('SELECT COUNT(*) FROM estoque').fetchone()[0] == 0
    assert conn_clean.execute('SELECT COUNT(*) FROM estoque_movimentos').fetchone()[0] == 0
    assert not list(tmp_path.iterdir())


def test_falha_arquivo_desfaz_edicao(conn_clean, tmp_path, monkeypatch):
    eid = db.insert_estoque(conn_clean, dados()); old = db.get_estoque_item(conn_clean, eid)
    photo = blob()
    def fail(*a): raise OSError('falha simulada')
    monkeypatch.setattr(fotos_estoque.os, 'fsync', fail)
    with pytest.raises(OSError): db.update_estoque(conn_clean, eid, {'marca':'Alterada'}, foto=photo, pasta_fotos=tmp_path)
    assert db.get_estoque_item(conn_clean, eid) == old
    assert not list(tmp_path.iterdir())


def test_codigo_duplicado_e_limites_nao_alteram_dados(conn_clean):
    eid = db.insert_estoque(conn_clean, dados())
    with pytest.raises(ValidationError, match='código interno'):
        db.insert_estoque(conn_clean, dados())
    with pytest.raises(ValidationError, match='80'):
        db.update_estoque(conn_clean, eid, {'marca':'a'*81})
    assert db.get_estoque_item(conn_clean, eid)['marca'] == 'Suvinil'


def test_lixeira_preserva_foto_independente_do_id(conn_clean, tmp_path):
    c=conn_clean; eid=db.insert_estoque(c, dados(), foto=blob(), pasta_fotos=tmp_path)
    original=db.get_estoque_item(c,eid)
    history=[tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos')]
    db.delete_estoque(c,eid)
    lix=c.execute("SELECT id FROM lixeira WHERE tipo='estoque' AND ref_id=?",(eid,)).fetchone()[0]
    kind,new_id=db.restaurar_lixeira(c,lix)
    restored=db.get_estoque_item(c,new_id)
    assert restored['foto_arquivo']==original['foto_arquivo'] and restored['marca']=='Suvinil'
    assert (tmp_path/restored['foto_arquivo']).is_file()
    assert [tuple(r) for r in c.execute('SELECT * FROM estoque_movimentos')]==history


def test_formulario_multipart_e_foto_privada(client, client_viewer, client_anon, monkeypatch, tmp_path):
    import app
    monkeypatch.setitem(app.app.config,'UPLOAD_FOLDER',str(tmp_path))
    response=post_form(client,'/estoque/novo',data={**dados(),'foto':(picture(),'material.png')},content_type='multipart/form-data')
    assert response.status_code==302 and '/estoque/item/' in response.location
    with closing(db.get_conn()) as c:
        item=c.execute("SELECT * FROM estoque WHERE codigo_interno='TIN-001'").fetchone()
        eid=item['id']
    url=f'/estoque/item/{eid}'
    assert 'Branco neve' in client.get(url).get_data(as_text=True)
    photo=client.get(url+'/foto')
    assert photo.status_code==200 and photo.mimetype=='image/jpeg'
    assert photo.headers['Cache-Control']=='private, no-store'
    assert client_anon.get(url+'/foto').status_code==302
    reader,_=client_viewer
    assert reader.get(url+'/foto').status_code==200
    html=reader.get(url).get_data(as_text=True)
    assert 'Editar cadastro e foto' not in html and '123,45' not in html
    assert reader.get(f'/estoque/editar/{eid}').status_code==302


@pytest.mark.parametrize('name,contents',[('invalida.jpg',b'nao e imagem'),('imagem.svg',b'<svg/>')])
def test_upload_invalido_preserva_formulario_sem_criar(client,name,contents):
    response=post_form(client,'/estoque/novo',data={**dados(),'foto':(BytesIO(contents),name)},content_type='multipart/form-data')
    assert response.status_code==200
    assert 'value="Suvinil"' in response.get_data(as_text=True)
    with closing(db.get_conn()) as c:
        assert not c.execute("SELECT 1 FROM estoque WHERE codigo_interno='TIN-001'").fetchone()


def test_campos_forjados_nao_definem_arquivo(client):
    response=post_form(client,'/estoque/novo',data={**dados(),'foto_arquivo':'../../segredo'})
    assert response.status_code==302
    with closing(db.get_conn()) as c:
        assert c.execute("SELECT foto_arquivo FROM estoque WHERE codigo_interno='TIN-001'").fetchone()[0]==''


def test_migracao_idempotente_preserva_colunas_antigas(conn):
    before=[tuple(row) for row in conn.execute('SELECT id,produto,quantidade,preco_unit FROM estoque ORDER BY id')]
    for _ in range(2): db._ensure_columns(conn)
    assert [tuple(row) for row in conn.execute('SELECT id,produto,quantidade,preco_unit FROM estoque ORDER BY id')]==before
    assert not conn.execute('PRAGMA foreign_key_check').fetchall()
