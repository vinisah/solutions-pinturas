"""Transações compostas e identificação de reenvios, sem dependência HTTP."""
from contextlib import contextmanager
import hashlib
import json
import secrets

from brasil import agora_br
from exceptions import ValidationError


def conferir_versao(atual, esperada):
    """Chamadas internas podem omitir; formulários devem fornecer a versão lida."""
    if esperada is None:
        return
    try:
        numero = int(esperada)
    except (ValueError, TypeError):
        raise ValidationError('Reabra o cadastro antes de salvar.') from None
    if numero != atual:
        raise ValidationError('Este cadastro foi alterado após a abertura do formulário. Seu preenchimento foi mantido; reabra os dados atuais e confira as diferenças antes de salvar.')


@contextmanager
def transacao(conn, *, commit=True):
    started = not conn.in_transaction
    if started:
        conn.execute('BEGIN IMMEDIATE')
    name = 'op_' + secrets.token_hex(8)
    conn.execute(f'SAVEPOINT {name}')
    try:
        yield
    except Exception:
        conn.execute(f'ROLLBACK TO {name}')
        conn.execute(f'RELEASE {name}')
        if started:
            conn.rollback()
        raise
    else:
        conn.execute(f'RELEASE {name}')
        if commit:
            conn.commit()


def assinatura(dados):
    payload = json.dumps(dados, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def resultado_anterior(conn, chave, dados):
    if not chave:
        return None
    row = conn.execute('SELECT assinatura,resultado FROM operacoes_confirmadas WHERE chave=?', (chave,)).fetchone()
    if row:
        if row['assinatura'] != assinatura(dados):
            raise ValidationError('Este formulário já foi enviado com outros dados. Abra uma nova operação.')
        return json.loads(row['resultado'])
    return None


def confirmar_operacao(conn, chave, dados, resultado):
    if chave:
        conn.execute('INSERT INTO operacoes_confirmadas(chave,assinatura,resultado,criado_em) VALUES (?,?,?,?)',
                     (chave, assinatura(dados), json.dumps(resultado), agora_br().isoformat(timespec='seconds')))
