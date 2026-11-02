from io import BytesIO
import pytest
import database as db
from services.fotos_diarios import anexar_lote
from tests.test_diarios_fotos_validacao import imagem
from tests.test_diarios_fotos_armazenamento import diario
from tests.forms import form_data


def test_arquivo_invalido_cancela_lote(conn,tmp_path):
    did = diario(conn)
    antes = db.get_diario(conn,did)
    with pytest.raises(db.ValidationError):
        anexar_lote(conn,did,[(imagem(),'.png'),(b'invalido','.png')],'Outros','','Teste',tmp_path)
    assert db.get_diario(conn,did) == antes
    assert list(tmp_path.iterdir()) == []


def test_falha_no_segundo_arquivo_desfaz_lote(conn,tmp_path,monkeypatch):
    did = diario(conn)
    antes = db.get_diario(conn,did)
    chamadas = []
    def falhar_segundo(fd):
        chamadas.append(fd)
        if len(chamadas)==2:
            raise OSError('Falha de disco')
    monkeypatch.setattr('services.fotos_diarios.os.fsync',falhar_segundo)
    with pytest.raises(OSError):
        anexar_lote(conn,did,[(imagem(),'.png')]*2,'Outros','','Teste',tmp_path,chave='falha')
    assert db.get_diario(conn,did) == antes
    assert list(tmp_path.iterdir()) == []
    assert not conn.execute("SELECT 1 FROM operacoes_confirmadas WHERE chave='falha'").fetchone()


def test_limite_verifica_lote_inteiro(conn,tmp_path):
    did = diario(conn)
    for i in range(7):
        db.add_diario_foto(conn,did,f'antiga{i}.png','Outros','','Teste')
    with pytest.raises(db.ValidationError,match='mais 1 foto'):
        anexar_lote(conn,did,[(imagem(),'.png')]*2,'Outros','','Teste',tmp_path)
    assert len(db.get_diario(conn,did)['fotos'])==7
    assert list(tmp_path.iterdir())==[]


def test_reenvio_mesma_versao_nao_duplica_e_dados_diferentes_recusados(conn,tmp_path):
    did = diario(conn)
    versao = db.get_diario(conn,did)['versao']
    args = (conn,did,[(imagem(),'.png')]*2,'Outros','','Teste',tmp_path)
    ids = anexar_lote(*args,versao=versao,chave='reenvio')
    assert anexar_lote(*args,versao=versao,chave='reenvio') == ids
    assert len(list(tmp_path.iterdir()))==2
    assert len(db.get_diario(conn,did)['fotos'])==2
    with pytest.raises(db.ValidationError,match='outros dados'):
        anexar_lote(conn,did,[(imagem(),'.png')],'Outros','','Teste',tmp_path,versao=versao,chave='reenvio')
    with pytest.raises(db.ValidationError,match='alterado após'):
        anexar_lote(*args,versao=versao,chave='outro-formulario')


def test_http_formulario_real_reenvio_e_protecao(client):
    conn = db.get_conn()
    try:
        did = diario(conn)
        dados = form_data(client,f'/diarios/{did}')
        url = f'/diarios/{did}/fotos'
        def enviar(campos):
            return client.post(url,data={**campos,'fotos':[(BytesIO(imagem()),'a.png'),(BytesIO(imagem()),'b.png')]},
                               content_type='multipart/form-data',follow_redirects=True)
        assert 'Envio confirmado: 2' in enviar(dados).get_data(as_text=True)
        assert 'Envio confirmado: 2' in enviar(dados).get_data(as_text=True)
        assert len(db.get_diario(conn,did)['fotos'])==2
        atuais = form_data(client,f'/diarios/{did}')
        atuais.pop('versao')
        enviar(atuais)
        assert len(db.get_diario(conn,did)['fotos'])==2
        atuais = form_data(client,f'/diarios/{did}')
        atuais.pop('operacao_token')
        enviar(atuais)
        assert len(db.get_diario(conn,did)['fotos'])==2
    finally:
        conn.close()
