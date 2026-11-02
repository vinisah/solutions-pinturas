"""Arquivos privados de EPI; referências e arquivos confirmados juntos."""
from io import BytesIO
from pathlib import Path
import hashlib
import os
import secrets
from PIL import Image, ImageOps
from brasil import agora_br
from exceptions import ValidationError
from .fotos_diarios import validar_imagem, caminho_foto
from .transacoes import transacao, resultado_anterior, confirmar_operacao
from .estoque import _item, _versao, tipo_item
from .epi import obter_entrega, texto

LIMITE = 10 * 1024 * 1024


def preparar(arquivo, foto=False):
    if not arquivo or not arquivo.filename:
        raise ValidationError('Selecione um arquivo.')
    blob = arquivo.read(LIMITE + 1)
    if not blob or len(blob) > LIMITE:
        raise ValidationError('Use um arquivo de até 10 MB.')
    ext = Path(arquivo.filename).suffix.lower()
    if ext == '.pdf' and not foto:
        if not blob.startswith(b'%PDF-') or b'%%EOF' not in blob[-1024:]:
            raise ValidationError('PDF inválido ou incompleto.')
        return blob, '.pdf', 'application/pdf'
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        raise ValidationError('Envie JPG, PNG ou WebP.' if foto else 'Envie PDF, JPG, PNG ou WebP.')
    validar_imagem(blob, ext)
    # Fotos de catálogo são normalizadas e reduzidas, sem metadados de localização.
    # Comprovantes preservam os bytes originais e são sempre baixados como anexo.
    if foto:
        with Image.open(BytesIO(blob)) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((1800, 1800))
            output = BytesIO()
            image.save(output, format='JPEG', quality=88, optimize=True)
        return output.getvalue(), '.jpg', 'image/jpeg'
    return blob, ext, {'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp'}[ext]


def anexar(conn, pasta, blob, ext, mime, usuario, *, estoque_id=None, ref=None, versao=None, motivo='', chave):
    foto = estoque_id is not None
    sha = hashlib.sha256(blob).hexdigest()
    payload = ['arquivo_epi', estoque_id, ref, sha, versao, motivo, usuario]
    criado = None
    try:
        with transacao(conn):
            anterior = resultado_anterior(conn, chave, payload)
            if anterior is not None:
                return anterior['id']
            if foto:
                item = _item(conn, estoque_id)
                if tipo_item(item) != 'EPI':
                    raise ValidationError('Foto permitida somente para EPI.')
                if versao is None:
                    raise ValidationError('Reabra os detalhes do EPI antes de salvar a foto.')
                _versao(item, versao)
                conn.execute('UPDATE estoque SET versao=versao+1 WHERE id=?', (estoque_id,))
                motivo = 'Foto do catálogo atualizada'
            else:
                obter_entrega(conn, ref)
                existe = conn.execute('SELECT 1 FROM epi_arquivos WHERE entrega_ref=?', (ref,)).fetchone()
                motivo = texto(motivo, 'Motivo da substituição', 500, 5 if existe else 0)
            nome = secrets.token_hex(24) + ext
            base = Path(pasta)
            base.mkdir(parents=True, exist_ok=True)
            destino = caminho_foto(base, nome)
            with destino.open('xb') as output:
                criado = destino
                output.write(blob)
                output.flush()
                os.fsync(output.fileno())
            aid = conn.execute('''INSERT INTO epi_arquivos
                (estoque_id,entrega_ref,tipo,arquivo,mime,sha256,criado_em,usuario,motivo)
                VALUES (?,?,?,?,?,?,?,?,?)''', (estoque_id, ref, 'foto' if foto else 'comprovante',
                nome, mime, sha, agora_br().isoformat(timespec='seconds'), usuario, motivo)).lastrowid
            confirmar_operacao(conn, chave, payload, {'id': aid})
            return aid
    except Exception:
        if criado:
            criado.unlink(missing_ok=True)
        raise
