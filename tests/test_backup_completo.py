import json
import sqlite3
import zipfile
import pytest
from services.backup import criar_pacote,verificar_pacote


def preparar(tmp_path):
    banco=tmp_path/'origem.db'
    uploads=tmp_path/'uploads'
    (uploads/'diarios').mkdir(parents=True)
    conn=sqlite3.connect(banco)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA wal_autocheckpoint=0')
    conn.execute('CREATE TABLE diario_fotos(arquivo TEXT)')
    conn.execute("INSERT INTO diario_fotos VALUES ('foto.png')")
    conn.commit()
    (uploads/'diarios'/'foto.png').write_bytes(b'Conteudo preservado')
    return banco,uploads,conn


def test_pacote_inclui_banco_wal_uploads_e_hashes(tmp_path):
    banco,uploads,conn=preparar(tmp_path)
    try:
        destino=criar_pacote(banco,uploads,tmp_path/'backup.zip')
        manifesto=verificar_pacote(destino)
        assert set(manifesto['arquivos'])=={'data.db','uploads/diarios/foto.png'}
        with zipfile.ZipFile(destino) as z:
            assert z.read('uploads/diarios/foto.png')==b'Conteudo preservado'
            copia=tmp_path/'conferencia.db'
            copia.write_bytes(z.read('data.db'))
        with sqlite3.connect(copia) as c:
            assert c.execute('SELECT arquivo FROM diario_fotos').fetchone()[0]=='foto.png'
            assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    finally:
        conn.close()


def test_foto_ausente_impede_pacote_incompleto(tmp_path):
    banco,uploads,conn=preparar(tmp_path)
    try:
        (uploads/'diarios'/'foto.png').unlink()
        with pytest.raises(ValueError,match='foto referenciada'):
            criar_pacote(banco,uploads,tmp_path/'backup.zip')
        assert not (tmp_path/'backup.zip').exists()
        assert not list(tmp_path.glob('backup-em-preparo-*'))
    finally:
        conn.close()


def test_backup_existente_nao_e_sobrescrito(tmp_path):
    banco,uploads,conn=preparar(tmp_path)
    try:
        destino=tmp_path/'backup.zip'
        destino.write_bytes(b'backup anterior')
        with pytest.raises(ValueError,match='já existe'):
            criar_pacote(banco,uploads,destino)
        assert destino.read_bytes()==b'backup anterior'
    finally:
        conn.close()


def test_verificacao_detecta_conteudo_alterado(tmp_path):
    banco,uploads,conn=preparar(tmp_path)
    try:
        original=criar_pacote(banco,uploads,tmp_path/'backup.zip')
        alterado=tmp_path/'alterado.zip'
        with zipfile.ZipFile(original) as origem,zipfile.ZipFile(alterado,'w') as destino:
            for nome in origem.namelist():
                destino.writestr(nome,b'alterado' if nome.endswith('foto.png') else origem.read(nome))
        with pytest.raises(ValueError,match='corrompido|Tamanho'):
            verificar_pacote(alterado)
    finally:
        conn.close()
