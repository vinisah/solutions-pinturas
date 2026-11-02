from pathlib import Path
import database as db
from services.fotos_diarios import anexar
from routes.diario import _uploads_dir
from tests.test_diario import _obra,_func,_diario_completo
from tests.test_diarios_fotos_validacao import imagem
from tests.forms import post_form


def preparar(conn):
    did=_diario_completo(conn,_obra(conn),_func(conn),com_foto=False)
    fid=anexar(conn,did,imagem(),'.png','Outros','Foto histórica','Conferente',_uploads_dir())
    foto=db.get_diario(conn,did)['fotos'][0]
    return did,fid,foto['arquivo']


def test_remover_foto_revisada_preserva_imagem_consultavel(client):
    conn=db.get_conn()
    try:
        did,fid,nome=preparar(conn)
        db.enviar_diario(conn,did)
        db.pedir_correcao_diario(conn,did,'Revisor','Corrigir fotos')
        response=post_form(client,f'/diarios/foto/{fid}/excluir',follow_redirects=True)
        assert 'arquivo foi preservado' in response.get_data(as_text=True)
        assert not db.get_diario(conn,did)['fotos']
        assert (Path(_uploads_dir())/nome).exists()
        assert client.get(f'/diarios/foto/{nome}').data==imagem()
        assert f'/diarios/foto/{nome}' in client.get(f'/diarios/historico?diario={did}').get_data(as_text=True)
    finally:
        conn.close()


def test_foto_nao_revisada_removida_nao_e_servida(client):
    conn=db.get_conn()
    try:
        did,fid,nome=preparar(conn)
        post_form(client,f'/diarios/foto/{fid}/excluir')
        assert not (Path(_uploads_dir())/nome).exists()
        assert client.get(f'/diarios/foto/{nome}').status_code==404
    finally:
        conn.close()


def test_foto_arquivada_continua_acessivel_para_consulta(client):
    conn=db.get_conn()
    try:
        did,_,nome=preparar(conn)
        db.delete_diario(conn,did)
        assert client.get(f'/diarios/foto/{nome}').status_code==200
    finally:
        conn.close()


def test_arquivo_sem_referencia_e_caminho_externo_nao_sao_servidos(client):
    pasta=Path(_uploads_dir())
    (pasta/'sem_referencia.png').write_bytes(imagem())
    assert client.get('/diarios/foto/sem_referencia.png').status_code==404
    assert client.get('/diarios/foto/..%5Cfora.png').status_code==404
