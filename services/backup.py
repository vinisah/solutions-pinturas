"""Pacotes verificáveis de dados e uploads, sem substituir a instalação ativa."""
import hashlib
import json
import re
import stat
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from brasil import agora_br


def _hash(arquivo):
    digest = hashlib.sha256()
    with Path(arquivo).open('rb') as stream:
        for bloco in iter(lambda: stream.read(1024*1024), b''):
            digest.update(bloco)
    return digest.hexdigest()


def _fotos_referenciadas(conn):
    tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    fotos = set()
    if 'diario_fotos' in tabelas:
        fotos.update(r[0] for r in conn.execute('SELECT arquivo FROM diario_fotos'))
    if 'diario_eventos' in tabelas:
        for row in conn.execute('SELECT antes_json,depois_json FROM diario_eventos'):
            for valor in row:
                fotos.update(f.get('arquivo') for f in json.loads(valor).get('fotos',[]))
    if 'lixeira' in tabelas:
        for row in conn.execute("SELECT snapshot_json FROM lixeira WHERE tipo='diario'"):
            fotos.update(f.get('arquivo') for f in json.loads(row[0]).get('filhos',{}).get('diario_fotos',[]))
    return {f for f in fotos if f}


def criar_pacote(banco, uploads, destino):
    banco, uploads, destino = Path(banco).resolve(), Path(uploads).resolve(), Path(destino).resolve()
    if not banco.is_file():
        raise ValueError('Banco de origem não encontrado.')
    if destino.exists():
        raise ValueError('O destino já existe. Escolha outro nome de backup.')
    if destino == banco or destino.is_relative_to(uploads):
        raise ValueError('O backup deve ficar fora do banco e da pasta de uploads.')
    destino.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='backup-em-preparo-',dir=destino.parent) as temporario:
        pasta = Path(temporario)
        snapshot = pasta/'data.db'
        pacote = pasta/'dados.zip'
        trava = sqlite3.connect(banco,timeout=30)
        origem = sqlite3.connect(banco.as_uri()+'?mode=ro',uri=True)
        copia = sqlite3.connect(snapshot)
        try:
            trava.execute('BEGIN IMMEDIATE')
            origem.backup(copia)
            if copia.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('A cópia do banco não passou na verificação de integridade.')
            referencias = _fotos_referenciadas(copia)
            for nome in referencias:
                caminho = (uploads/'diarios'/nome).resolve()
                if '/' in nome or '\\' in nome or caminho.parent != uploads/'diarios' or not caminho.is_file():
                    raise ValueError('Há foto referenciada ausente ou com caminho inválido: '+nome)
            _verificar_arquivos_epi(copia, uploads)
            copia.close()
            arquivos = [('data.db',snapshot)]
            if uploads.exists():
                for arquivo in sorted(uploads.rglob('*')):
                    if arquivo.is_symlink() or not arquivo.resolve().is_relative_to(uploads):
                        raise ValueError('Uploads contêm um vínculo externo. Confira a pasta antes do backup.')
                    if arquivo.is_file():
                        arquivos.append(('uploads/'+arquivo.relative_to(uploads).as_posix(),arquivo))
            manifesto = {'formato':1,'criado_em':agora_br().isoformat(timespec='seconds'),'arquivos':{}}
            with zipfile.ZipFile(pacote,'w',compression=zipfile.ZIP_DEFLATED) as z:
                for nome,arquivo in arquivos:
                    antes = _hash(arquivo)
                    tamanho = arquivo.stat().st_size
                    z.write(arquivo,nome)
                    if _hash(arquivo) != antes or arquivo.stat().st_size != tamanho:
                        raise ValueError('Um arquivo mudou durante o backup. Repita a operação.')
                    manifesto['arquivos'][nome] = {'sha256':antes,'bytes':tamanho}
                z.writestr('manifesto.json',json.dumps(manifesto,ensure_ascii=False,indent=2))
        finally:
            copia.close()
            origem.close()
            trava.rollback()
            trava.close()
        verificar_pacote(pacote)
        # Criação exclusiva evita sobrescrever um backup criado simultaneamente.
        criado = False
        try:
            with destino.open('xb') as saida, pacote.open('rb') as entrada:
                criado = True
                for bloco in iter(lambda:entrada.read(1024*1024),b''):
                    saida.write(bloco)
        except Exception:
            if criado:
                destino.unlink(missing_ok=True)
            raise
    return destino


def _verificar_aberto(z, pasta=None):
    nomes = z.namelist()
    if len(nomes) != len({nome.casefold() for nome in nomes}):
        raise ValueError('Backup contém nomes de arquivo repetidos.')
    manifesto = json.loads(z.read('manifesto.json'))
    if manifesto.get('formato') != 1 or 'data.db' not in manifesto.get('arquivos',{}):
        raise ValueError('Formato de backup inválido.')
    if set(nomes) != set(manifesto['arquivos']) | {'manifesto.json'}:
        raise ValueError('Conteúdo do backup difere do manifesto.')
    for nome,meta in manifesto['arquivos'].items():
        caminho = PurePosixPath(nome)
        reservados = {'CON','PRN','AUX','NUL'} | {f'{p}{n}' for p in ('COM','LPT') for n in range(1,10)}
        if ('\\' in nome or ':' in nome or caminho.is_absolute() or '..' in caminho.parts
                or caminho.as_posix() != nome or nome.endswith('/')
                or any(p.endswith((' ','.')) or p.split('.')[0].upper() in reservados
                       or any(ord(c)<32 or c in '<>"|?*' for c in p) for p in caminho.parts)
                or (nome!='data.db' and not nome.startswith('uploads/'))):
            raise ValueError('Backup contém caminho inválido.')
        info = z.getinfo(nome)
        modo = stat.S_IFMT(info.external_attr >> 16)
        if modo not in (0, stat.S_IFREG):
            raise ValueError('Backup contém arquivo especial ou vínculo.')
        if (not isinstance(meta,dict) or type(meta.get('bytes')) is not int or meta['bytes']<0
                or not isinstance(meta.get('sha256'),str)
                or not re.fullmatch('[0-9a-f]{64}',meta['sha256']) or info.file_size != meta['bytes']):
            raise ValueError('Tamanho ou metadados de arquivo inválidos no backup.')
        digest, tamanho = hashlib.sha256(), 0
        saida = None
        try:
            if pasta is not None:
                destino = pasta.joinpath(*caminho.parts)
                destino.parent.mkdir(parents=True,exist_ok=True)
                saida = destino.open('xb')
            with z.open(nome) as arquivo:
                for bloco in iter(lambda:arquivo.read(1024*1024),b''):
                    tamanho += len(bloco)
                    if tamanho > meta['bytes']:
                        raise ValueError('Tamanho de arquivo inválido no backup.')
                    digest.update(bloco)
                    if saida is not None:
                        saida.write(bloco)
        finally:
            if saida is not None:
                saida.close()
        if tamanho != meta['bytes'] or digest.hexdigest() != meta['sha256']:
            raise ValueError('Arquivo corrompido ou alterado no backup: '+nome)
    return manifesto


def verificar_pacote(pacote):
    with zipfile.ZipFile(pacote) as z:
        return _verificar_aberto(z)


def _verificar_arquivos_epi(conn, uploads):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='epi_arquivos'").fetchone():
        return
    base = (Path(uploads) / 'epi').resolve()
    for nome, sha in conn.execute('SELECT arquivo,sha256 FROM epi_arquivos'):
        arquivo = (base / nome).resolve()
        if not nome or '/' in nome or '\\' in nome or arquivo.parent != base or not arquivo.is_file():
            raise ValueError('Há arquivo de EPI referenciado ausente ou com caminho inválido: '+str(nome))
        if _hash(arquivo) != sha:
            raise ValueError('Arquivo de EPI difere do conteúdo registrado: '+nome)


def restaurar_pacote(pacote, destino):
    """Recupera dados em pasta nova; nunca abre o banco da instalação ativa."""
    destino = Path(destino).absolute()
    if destino.exists() or destino.is_symlink():
        raise ValueError('O destino já existe. Escolha uma pasta nova para recuperar os dados.')
    destino.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='recuperacao-em-preparo-',dir=destino.parent) as temporario:
        pasta = Path(temporario)/'dados'
        pasta.mkdir()
        with zipfile.ZipFile(pacote) as z:
            manifesto = _verificar_aberto(z,pasta)
        conn = sqlite3.connect((pasta/'data.db').as_uri()+'?mode=ro',uri=True)
        try:
            if conn.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('O banco recuperado não passou na verificação de integridade.')
            for nome in _fotos_referenciadas(conn):
                foto = (pasta/'uploads'/'diarios'/nome).resolve()
                if ('/' in nome or '\\' in nome or foto.parent != pasta/'uploads'/'diarios'
                        or not foto.is_file()):
                    raise ValueError('Há foto referenciada ausente ou com caminho inválido: '+nome)
            _verificar_arquivos_epi(conn, pasta/'uploads')
        finally:
            conn.close()
        (pasta/'uploads').mkdir(exist_ok=True)
        (pasta/'manifesto.json').write_text(json.dumps(manifesto,ensure_ascii=False,indent=2),encoding='utf-8')
        if destino.exists() or destino.is_symlink():
            raise ValueError('O destino já existe. Escolha uma pasta nova para recuperar os dados.')
        # No Windows, rename também recusa um destino criado simultaneamente.
        pasta.rename(destino)
    return destino
