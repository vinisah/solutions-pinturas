import pytest
from pathlib import Path
import database as db
from tests.forms import form_data
from tests.test_diarios_fotos_historico import preparar
from routes.diario import _uploads_dir


def test_conferencia_nao_remove_e_formulario_antigo_e_recusado(client):
    conn = db.get_conn()
    try:
        did, fid, nome = preparar(conn)
        url = f'/diarios/foto/{fid}/excluir'
        dados = form_data(client, url)
        assert conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
        conn.execute('UPDATE diarios SET resumo=? WHERE id=?',('Alterado depois da abertura',did))
        conn.commit()
        resposta = client.post(url,data=dados)
        assert 'alterado após a abertura' in resposta.get_data(as_text=True)
        assert conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
        assert (Path(_uploads_dir())/nome).exists()
    finally:
        conn.close()


def test_reenvio_nao_repete_limpeza_ou_remove_identidade_reutilizada(client):
    conn = db.get_conn()
    try:
        did,fid,nome = preparar(conn)
        foto = dict(conn.execute('SELECT * FROM diario_fotos WHERE id=?',(fid,)).fetchone())
        url = f'/diarios/foto/{fid}/excluir'
        dados = form_data(client,url)
        assert client.post(url,data=dados).status_code == 302
        assert not conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
        # Simula reaparecimento da referência, que um reenvio não pode afetar.
        colunas = ','.join(foto)
        conn.execute(f'INSERT INTO diario_fotos({colunas}) VALUES ({",".join("?" for _ in foto)})',list(foto.values()))
        conn.commit()
        caminho = Path(_uploads_dir())/nome
        caminho.write_bytes(b'referencia restabelecida')
        client.post(url,data=dados)
        assert conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
        assert caminho.read_bytes() == b'referencia restabelecida'
    finally:
        conn.close()


@pytest.mark.parametrize('campo',['versao','operacao_token'])
def test_protecao_obrigatoria(client,campo):
    conn = db.get_conn()
    try:
        did,fid,nome = preparar(conn)
        url = f'/diarios/foto/{fid}/excluir'
        dados = form_data(client,url)
        dados.pop(campo)
        client.post(url,data=dados)
        assert conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
        assert (Path(_uploads_dir())/nome).exists()
    finally:
        conn.close()


def test_leitor_consulta_fotos_sem_controles_de_alteracao(client_viewer):
    client,csrf = client_viewer
    conn = db.get_conn()
    try:
        did,fid,nome = preparar(conn)
        resposta = client.get(f'/diarios/{did}')
        assert resposta.status_code == 200
        html = resposta.get_data(as_text=True)
        assert f'/diarios/foto/{nome}' in html
        assert 'id="form-fotos"' not in html
        assert f'/diarios/foto/{fid}/excluir' not in html
        assert client.get(f'/diarios/foto/{fid}/excluir').status_code == 302
        assert client.post(f'/diarios/foto/{fid}/excluir',data={'csrf_token':csrf}).status_code == 302
        assert client.post(f'/diarios/{did}/fotos',data={'csrf_token':csrf}).status_code == 302
        assert conn.execute('SELECT 1 FROM diario_fotos WHERE id=?',(fid,)).fetchone()
    finally:
        conn.close()
