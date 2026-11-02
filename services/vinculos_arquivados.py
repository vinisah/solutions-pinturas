"""Conferência de vínculos sem interpretar arquivo ilegível como ausência."""
import json
from exceptions import ValidationError


def possui_vinculo(conn, tipos, campo, id_):
    marcadores = ','.join('?' for _ in tipos)
    for row in conn.execute(f'SELECT tipo,snapshot_json FROM lixeira WHERE tipo IN ({marcadores})', tuple(tipos)):
        rotulo = 'diário' if row['tipo'] == 'diario' else 'arquivo'
        mensagem = f'Há um {rotulo} inválido na lixeira. Confira o arquivo antes de excluir cadastros vinculados.'
        try:
            snapshot = json.loads(row['snapshot_json'])
        except (ValueError, TypeError):
            raise ValidationError(mensagem) from None
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get('pai'), dict):
            raise ValidationError(mensagem)
        referencia = snapshot['pai'].get(campo)
        if referencia is None:
            continue
        if type(referencia) is not int or not 0 < referencia <= 9223372036854775807:
            raise ValidationError(mensagem)
        if referencia == id_:
            return True
    return False
