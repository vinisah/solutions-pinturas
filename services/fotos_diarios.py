"""Validação do conteúdo das imagens recebidas para diários."""
from io import BytesIO
import warnings
import os
import secrets
import hashlib
from pathlib import Path
from PIL import Image, UnidentifiedImageError
from exceptions import ValidationError
from constants import DIARIO_FOTO_MAX_BYTES, DIARIO_MAX_FOTOS
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao


def caminho_foto(pasta, nome):
    base = Path(pasta).resolve()
    if not nome or '/' in nome or '\\' in nome:
        raise ValidationError('Nome de arquivo de foto inválido.')
    destino = (base / nome).resolve()
    if destino.parent != base:
        raise ValidationError('Arquivo fora da pasta de fotos.')
    return destino


def arquivo_referenciado(conn, nome):
    if conn.execute('SELECT 1 FROM diario_fotos WHERE arquivo=? LIMIT 1',(nome,)).fetchone():
        return True
    for coluna in ('antes_json','depois_json'):
        if conn.execute(f'''SELECT 1 FROM diario_eventos e,
                json_each(CASE WHEN json_valid(e.{coluna}) THEN e.{coluna} ELSE '{{}}' END,'$.fotos') f
                WHERE json_extract(f.value,'$.arquivo')=? LIMIT 1''',(nome,)).fetchone():
            return True
    return conn.execute('''SELECT 1 FROM lixeira l,
        json_each(CASE WHEN json_valid(l.snapshot_json) THEN l.snapshot_json ELSE '{}' END,'$.filhos.diario_fotos') f
        WHERE l.tipo='diario' AND json_extract(f.value,'$.arquivo')=? LIMIT 1''',(nome,)).fetchone() is not None


def anexar(conn, diario_id, blob, extensao, categoria, legenda, quem, pasta):
    return anexar_lote(conn,diario_id,[(blob,extensao)],categoria,legenda,quem,pasta)[0]


def anexar_lote(conn, diario_id, imagens, categoria, legenda, quem, pasta, *, versao=None, chave=None):
    """Confirma todo o lote ou desfaz referências e arquivos criados nesta tentativa."""
    import database as db
    if not imagens or len(imagens) > DIARIO_MAX_FOTOS:
        raise ValidationError(f'Selecione de 1 a {DIARIO_MAX_FOTOS} fotos por envio.')
    for blob, extensao in imagens:
        if len(blob) > DIARIO_FOTO_MAX_BYTES:
            raise ValidationError('Foto acima do limite de tamanho. Comprima a imagem.')
        validar_imagem(blob, extensao)
    payload = ['anexar_fotos_diario', diario_id, categoria, legenda, quem, versao,
               [(hashlib.sha256(blob).hexdigest(),extensao) for blob,extensao in imagens]]
    criados = []
    try:
        with transacao(conn):
            anterior = resultado_anterior(conn,chave,payload)
            if anterior is not None:
                return anterior
            diario = conn.execute('SELECT versao FROM diarios WHERE id=?',(diario_id,)).fetchone()
            if not diario:
                raise ValidationError('Diário não encontrado.')
            conferir_versao(diario['versao'],versao)
            quantidade = conn.execute('SELECT COUNT(*) FROM diario_fotos WHERE diario_id=?',(diario_id,)).fetchone()[0]
            if quantidade + len(imagens) > DIARIO_MAX_FOTOS:
                raise ValidationError(f'O diário comporta mais {DIARIO_MAX_FOTOS-quantidade} foto(s). Reduza a seleção.')
            ids = []
            base = Path(pasta).resolve()
            for blob,extensao in imagens:
                nome = f'{diario_id}_{secrets.token_hex(16)}{extensao}'
                destino = caminho_foto(base,nome)
                ids.append(db.add_diario_foto(conn,diario_id,nome,categoria,legenda,quem,
                                              max_fotos=DIARIO_MAX_FOTOS,commit=False))
                base.mkdir(parents=True,exist_ok=True)
                with destino.open('xb') as arquivo:
                    criados.append(destino)
                    arquivo.write(blob)
                    arquivo.flush()
                    os.fsync(arquivo.fileno())
            confirmar_operacao(conn,chave,payload,ids)
        return ids
    except Exception:
        conn.rollback()
        for destino in criados:
            destino.unlink(missing_ok=True)
        raise


def validar_imagem(blob, extensao):
    formatos = {'.jpg':'JPEG','.jpeg':'JPEG','.png':'PNG','.webp':'WEBP'}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(blob)) as img:
                if img.format != formatos.get(extensao):
                    raise ValidationError('O conteúdo da imagem não corresponde ao formato do arquivo.')
                if img.width * img.height > 25_000_000:
                    raise ValidationError('Imagem com resolução muito alta. Reduza para até 25 milhões de pixels.')
                if getattr(img,'n_frames',1) != 1:
                    raise ValidationError('Envie uma foto estática, sem animação.')
                img.verify()
            with Image.open(BytesIO(blob)) as img:
                img.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError('Arquivo de imagem inválido ou incompleto. Selecione uma foto válida.') from None
