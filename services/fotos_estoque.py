"""Foto do catálogo de materiais, privada e preservada com o cadastro na Lixeira."""
import hashlib
import os
import secrets
from pathlib import Path
from .fotos_diarios import caminho_foto


def preparar(arquivo):
    from .arquivos_epi import preparar as preparar_arquivo
    return preparar_arquivo(arquivo, foto=True)[0]


def assinatura(blob):
    return hashlib.sha256(blob).hexdigest() if blob is not None else None


def gravar(pasta, blob, criados):
    base = Path(pasta)
    base.mkdir(parents=True, exist_ok=True)
    nome = secrets.token_hex(24) + '.jpg'
    path = caminho_foto(base, nome)
    with path.open('xb') as output:
        criados.append(path)
        output.write(blob)
        output.flush()
        os.fsync(output.fileno())
    return nome


def desfazer(criados):
    for path in criados:
        path.unlink(missing_ok=True)
