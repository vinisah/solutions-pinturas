import hashlib
import json
import sqlite3
import zipfile

import pytest

from services.backup import criar_pacote, restaurar_pacote
from tests.test_backup_completo import preparar


def escrever_pacote(path, arquivos):
    manifesto = {'formato': 1, 'arquivos': {
        nome: {'bytes': len(valor), 'sha256': hashlib.sha256(valor).hexdigest()}
        for nome, valor in arquivos.items()}}
    with zipfile.ZipFile(path, 'w') as z:
        for nome, valor in arquivos.items():
            z.writestr(nome, valor)
        z.writestr('manifesto.json', json.dumps(manifesto))
    return path


def test_recuperacao_preserva_dados_fotos_e_origem(tmp_path):
    banco, uploads, conn = preparar(tmp_path)
    try:
        pacote = criar_pacote(banco, uploads, tmp_path/'backup.zip')
        destino = restaurar_pacote(pacote, tmp_path/'recuperado')
        with sqlite3.connect(destino/'data.db') as recuperado:
            assert recuperado.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert recuperado.execute('SELECT arquivo FROM diario_fotos').fetchall() == [('foto.png',)]
        assert (destino/'uploads/diarios/foto.png').read_bytes() == b'Conteudo preservado'
        assert conn.execute('SELECT arquivo FROM diario_fotos').fetchall() == [('foto.png',)]
        assert not list(tmp_path.glob('recuperacao-em-preparo-*'))
    finally:
        conn.close()


def test_destino_existente_intocado(tmp_path):
    destino = tmp_path/'existente'
    destino.mkdir()
    (destino/'importante.txt').write_text('preservar')
    with pytest.raises(ValueError, match='já existe'):
        restaurar_pacote(tmp_path/'inexistente.zip', destino)
    assert (destino/'importante.txt').read_text() == 'preservar'


@pytest.mark.parametrize('nome', [
    'uploads/../../fora.txt', 'uploads/./foto.png', 'uploads//foto.png',
    'uploads/CON.txt', 'uploads/foto.png.', 'uploads/foto.png ',
    'uploads/foto:stream', 'uploads\\foto.png', '/uploads/foto.png',
])
def test_caminho_perigoso_recusado_sem_publicar(tmp_path, nome):
    pacote = escrever_pacote(tmp_path/'ruim.zip', {'data.db': b'dados', nome: b'foto'})
    with pytest.raises(ValueError, match='caminho inválido|difere do manifesto'):
        restaurar_pacote(pacote, tmp_path/'recuperado')
    assert not (tmp_path/'recuperado').exists()
    assert not list(tmp_path.glob('recuperacao-em-preparo-*'))
    assert not (tmp_path/'fora.txt').exists()


def test_banco_invalido_recusado_mesmo_com_hash_correto(tmp_path):
    pacote = escrever_pacote(tmp_path/'ruim.zip', {'data.db': b'nao sou sqlite'})
    with pytest.raises(sqlite3.DatabaseError):
        restaurar_pacote(pacote, tmp_path/'recuperado')
    assert not (tmp_path/'recuperado').exists()


def test_foto_referenciada_ausente_recusa_recuperacao(tmp_path):
    banco, uploads, conn = preparar(tmp_path)
    conn.close()
    pacote = escrever_pacote(tmp_path/'incompleto.zip', {'data.db': banco.read_bytes()})
    with pytest.raises(ValueError, match='foto referenciada ausente'):
        restaurar_pacote(pacote, tmp_path/'recuperado')
    assert not (tmp_path/'recuperado').exists()


def test_colisao_de_maiusculas_recusada(tmp_path):
    pacote = escrever_pacote(tmp_path/'ruim.zip', {
        'data.db': b'dados', 'uploads/Foto.png': b'a', 'uploads/foto.png': b'b'})
    with pytest.raises(ValueError, match='repetidos'):
        restaurar_pacote(pacote, tmp_path/'recuperado')
    assert not (tmp_path/'recuperado').exists()


def test_hash_incorreto_recusa_publicacao(tmp_path):
    pacote = escrever_pacote(tmp_path/'ruim.zip', {'data.db': b'dados'})
    with zipfile.ZipFile(pacote) as z:
        manifesto = json.loads(z.read('manifesto.json'))
    manifesto['arquivos']['data.db']['sha256'] = '0'*64
    with zipfile.ZipFile(pacote, 'w') as z:
        z.writestr('data.db', b'dados')
        z.writestr('manifesto.json', json.dumps(manifesto))
    with pytest.raises(ValueError, match='corrompido'):
        restaurar_pacote(pacote, tmp_path/'recuperado')
    assert not (tmp_path/'recuperado').exists()
