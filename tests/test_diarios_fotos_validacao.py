from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
from PIL import Image
import database as db
from services.fotos_diarios import validar_imagem
from tests.test_diario import _obra
from tests.forms import form_data


def imagem(formato='PNG'):
    buffer=BytesIO()
    Image.new('RGB',(16,16),'white').save(buffer,format=formato)
    return buffer.getvalue()


@pytest.mark.parametrize('blob,ext',[(b'foto falsa','.jpg'),(imagem(),'.jpg'),(imagem()[:40],'.png')])
def test_conteudo_invalido_recusado(blob,ext):
    with pytest.raises(db.ValidationError):
        validar_imagem(blob,ext)


def test_imagens_estaticas_validas():
    for formato,ext in [('JPEG','.jpg'),('PNG','.png'),('WEBP','.webp')]:
        validar_imagem(imagem(formato),ext)


def test_upload_falso_nao_registra_foto(client,csrf_token):
    conn=db.get_conn()
    try:
        did=db.create_diario(conn,{'obra_id':_obra(conn),'data':'2026-09-18'},'Conferente')
        response=client.post(f'/diarios/{did}/fotos',data=form_data(client,f'/diarios/{did}',{'fotos':(BytesIO(b'foto falsa'),'foto.jpg')}),content_type='multipart/form-data',follow_redirects=True)
        assert 'imagem inválido' in response.get_data(as_text=True)
        assert not db.get_diario(conn,did)['fotos']
    finally:
        conn.close()


def test_limite_concorrente_nao_ultrapassa_numero_de_fotos(conn):
    did=db.create_diario(conn,{'obra_id':_obra(conn),'data':'2026-09-18'},'Conferente')
    barreira=Barrier(2)
    def anexar(n):
        c=db.get_conn()
        try:
            barreira.wait(timeout=10)
            try:
                db.add_diario_foto(c,did,f'{n}.jpg','Outros','','Conferente',max_fotos=1)
                return True
            except db.ValidationError:
                return False
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados=list(pool.map(anexar,range(2)))
    assert sorted(resultados)==[False,True]
    assert len(db.get_diario(conn,did)['fotos'])==1
