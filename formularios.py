"""Identificação assinada de operações para impedir reenvios acidentais."""
import hashlib
import secrets
from flask import current_app, request, session
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from exceptions import ValidationError


def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='operacao-autonomo-v1')


def token_operacao(rota=None):
    return _serializer().dumps({'usuario': session.get('user_id'),
                               'rota': rota or request.path, 'nonce': secrets.token_hex(16)})


def validar_operacao():
    token = request.form.get('operacao_token', '')
    if not token or len(token) > 1024:
        raise ValidationError('Reabra o formulário antes de confirmar esta operação.')
    try:
        data = _serializer().loads(token, max_age=8 * 3600)
    except (BadSignature, SignatureExpired):
        raise ValidationError('Este formulário expirou. Confira os dados e envie novamente.') from None
    if data.get('usuario') != session.get('user_id') or data.get('rota') != request.path:
        raise ValidationError('Formulário de outra operação. Reabra esta página.')
    return hashlib.sha256(token.encode()).hexdigest()
