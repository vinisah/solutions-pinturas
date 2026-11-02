import sqlite3
from pathlib import Path
import pytest
import database as db
from services.fotos_diarios import anexar
from tests.test_diarios_fotos_validacao import imagem
from tests.test_diario import _obra


def diario(conn):
    return db.create_diario(conn,{'obra_id':_obra(conn),'data':'2026-09-18'},'Conferente')


def test_grava_imagem_e_referencia_juntas(conn,tmp_path):
    did=diario(conn)
    blob=imagem()
    fid=anexar(conn,did,blob,'.png','Outros','Legenda','Conferente',tmp_path)
    foto=db.get_diario(conn,did)['fotos'][0]
    assert foto['id']==fid
    assert (tmp_path/foto['arquivo']).read_bytes()==blob


def test_falha_de_disco_remove_arquivo_parcial_e_referencia(conn,tmp_path,monkeypatch):
    did=diario(conn)
    before=db.get_diario(conn,did)
    def falhar(_):
        raise OSError('disco indisponível')
    monkeypatch.setattr('services.fotos_diarios.os.fsync',falhar)
    with pytest.raises(OSError):
        anexar(conn,did,imagem(),'.png','Outros','','Conferente',tmp_path)
    assert list(tmp_path.iterdir())==[]
    assert db.get_diario(conn,did)==before


def test_falha_commit_remove_imagem_e_desfaz_referencia(conn,tmp_path):
    did=diario(conn)
    before=db.get_diario(conn,did)
    class FalhaCommit:
        def __getattr__(self,nome):
            return getattr(conn,nome)
        def commit(self):
            raise sqlite3.OperationalError('falha de commit')
    with pytest.raises(sqlite3.OperationalError):
        anexar(FalhaCommit(),did,imagem(),'.png','Outros','','Conferente',tmp_path)
    assert list(tmp_path.iterdir())==[]
    assert db.get_diario(conn,did)==before


def test_nome_existente_nao_e_substituido_ou_apagado(conn,tmp_path,monkeypatch):
    did=diario(conn)
    monkeypatch.setattr('services.fotos_diarios.secrets.token_hex',lambda _: 'fixo')
    destino=tmp_path/f'{did}_fixo.png'
    destino.write_bytes(b'Arquivo anterior')
    with pytest.raises(FileExistsError):
        anexar(conn,did,imagem(),'.png','Outros','','Conferente',tmp_path)
    assert destino.read_bytes()==b'Arquivo anterior'
    assert not db.get_diario(conn,did)['fotos']
