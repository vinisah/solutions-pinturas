"""Formato e dígitos de CPF/CNPJ, incluindo CNPJ alfanumérico.

Verificação local; não consulta situação cadastral nem comprova titularidade.
Referências e decisões em docs/VALIDACAO_DOCUMENTOS_PLANEJADA.md.
"""
import re

from exceptions import ValidationError


def _digito(base, pesos):
    resto = sum((ord(char) - 48) * peso for char, peso in zip(base, pesos)) % 11
    return str(0 if resto < 2 else 11 - resto)


def normalizar_documento(valor):
    texto = str(valor or '').strip()
    if not texto:
        return ''
    erro = 'Informe um CPF ou CNPJ válido, com ou sem pontuação, ou deixe o campo vazio.'
    if not texto.isascii():
        raise ValidationError(erro)
    texto = texto.upper()
    if re.fullmatch(r'[0-9]{11}|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}', texto):
        numero = texto.replace('.', '').replace('-', '')
        base = numero[:9]
        primeiro = _digito(base, range(10, 1, -1))
        segundo = _digito(base + primeiro, range(11, 1, -1))
        if len(set(numero)) == 1 or numero[-2:] != primeiro + segundo:
            raise ValidationError(erro)
        return f'{numero[:3]}.{numero[3:6]}.{numero[6:9]}-{numero[9:]}'
    if re.fullmatch(r'[A-Z0-9]{12}[0-9]{2}|[A-Z0-9]{2}\.[A-Z0-9]{3}\.[A-Z0-9]{3}/[A-Z0-9]{4}-[0-9]{2}', texto):
        numero = texto.replace('.', '').replace('/', '').replace('-', '')
        base = numero[:12]
        primeiro = _digito(base, (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))
        segundo = _digito(base + primeiro, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))
        if len(set(numero)) == 1 or numero[-2:] != primeiro + segundo:
            raise ValidationError(erro)
        return f'{numero[:2]}.{numero[2:5]}.{numero[5:8]}/{numero[8:12]}-{numero[12:]}'
    raise ValidationError(erro)


def documento_a_conferir(valor):
    try:
        normalizar_documento(valor)
        return False
    except ValidationError:
        return True
