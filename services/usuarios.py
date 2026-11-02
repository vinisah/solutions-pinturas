"""Cadastros de acesso com validação, escrita serializada e conferência de versão."""
import re

from brasil import agora_br
from exceptions import ValidationError, NotFoundError
from .transacoes import transacao, assinatura, resultado_anterior, confirmar_operacao

PERMISSOES = tuple('perm_' + nome for nome in (
    'ferramentas', 'movimentacoes', 'kits', 'estoque', 'obras', 'funcionarios',
    'relatorios', 'configuracoes', 'cadastros', 'visualizacao', 'diario'))


def _flag(valor, campo):
    if valor in (True, 1, '1', 'on'):
        return 1
    if valor in (False, 0, '0', '', None):
        return 0
    raise ValidationError(f'{campo}: selecione uma opção válida.')


def versao_usuario(conn, id_):
    row = conn.execute('SELECT * FROM usuarios WHERE id=?', (id_,)).fetchone()
    if not row:
        raise NotFoundError('Usuário não encontrado.')
    # Atividade de login não invalida edição, mas alterações de acesso/senha sim.
    return assinatura({k: row[k] for k in row.keys() if k not in ('last_login', 'created_at')})


def _normalizar(conn, dados, atual=None):
    atual = atual or {}
    nome = str(dados.get('nome', atual.get('nome')) or '').strip()
    if not nome or len(nome) > 200:
        raise ValidationError('Informe o nome com até 200 caracteres.')
    role = dados.get('role', atual.get('role', 'user'))
    if role not in ('admin', 'user'):
        raise ValidationError('Perfil de usuário inválido.')
    ativo = _flag(dados.get('ativo', atual.get('ativo', 1)), 'Situação')
    vinculo = str(dados.get('funcionario_id') or '').strip()
    if vinculo and (not vinculo.isascii() or not vinculo.isdecimal() or not 0 < int(vinculo) <= 9223372036854775807):
        raise ValidationError('Selecione um funcionário válido.')
    fid = int(vinculo) if vinculo else None
    if fid and fid != atual.get('funcionario_id'):
        pessoa = conn.execute('SELECT status,excluido_em FROM funcionarios WHERE id=?', (fid,)).fetchone()
        if not pessoa or pessoa['status'] != 'Ativo' or pessoa['excluido_em']:
            raise ValidationError('Novos vínculos exigem um funcionário ativo. O vínculo anterior pode ser mantido ou removido.')
    from permissoes import campos_formulario, serializar, legado_compativel
    campos = {p: _flag(dados.get(p), 'Permissão') for p in PERMISSOES}
    if 'modelo_permissoes' in dados:
        try:
            grants = campos_formulario(dados)
        except ValueError as error:
            raise ValidationError(str(error)) from None
        if role != 'admin' and ativo and not fid and any(m + '.operar' in grants and m + '.terceiros' not in grants for m in ('movimentacoes', 'kits')):
            raise ValidationError('Vincule um funcionário para operar no próprio nome ou autorize operações por outros funcionários.')
        campos = {**legado_compativel(grants), 'permissoes_json': serializar(grants)}
    elif atual.get('permissoes_json') is not None:
        raise ValidationError('Reabra o usuário para conferir as permissões atuais.')
    return {'nome': nome, 'role': role, 'ativo': ativo, 'funcionario_id': fid, **campos}


def _senha(valor, obrigatoria=False):
    from auth import check_strong_password
    if not obrigatoria and not str(valor or '').strip():
        return ''
    ok, mensagem = check_strong_password(valor)
    if not ok:
        raise ValidationError('Senha inválida: ' + mensagem)
    return valor


def _auditar(conn, acao, id_, quem, alterados=()):
    # Nunca registra valores de senha, hash, salt ou tokens.
    detalhe = f'{acao} usuario_id={id_}'
    if alterados:
        detalhe += ' campos=' + ', '.join(alterados)
    conn.execute('INSERT INTO access_log(username,acao,ip,timestamp) VALUES (?,?,?,?)',
                 (quem or 'Sistema', detalhe, '', agora_br().isoformat(timespec='seconds')))


def criar(conn, dados, *, chave=None, quem=''):
    import database as db
    username = str(dados.get('username') or '').strip().lower()
    if not re.fullmatch(r'[a-z0-9._-]{3,32}', username):
        raise ValidationError('Username inválido: use 3 a 32 caracteres (letras, números, . _ -).')
    senha = _senha(dados.get('senha'), obrigatoria=True)
    with transacao(conn):
        novos = _normalizar(conn, dados)
        payload = ['criar_usuario', username, dict(novos), assinatura(senha), quem]
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        if conn.execute('SELECT 1 FROM usuarios WHERE username=?', (username,)).fetchone():
            raise ValidationError('Este nome de usuário já está em uso. Escolha outro.')
        h, salt = db._hash_pwd(senha)
        novos.update(username=username, senha_hash=h, salt=salt, created_at=agora_br().isoformat(timespec='seconds'))
        id_ = conn.execute(f"INSERT INTO usuarios ({','.join(novos)}) VALUES ({','.join('?' for _ in novos)})", list(novos.values())).lastrowid
        _auditar(conn, 'USUARIO_CRIADO', id_, quem)
        confirmar_operacao(conn, chave, payload, {'id': id_})
        return id_


def editar(conn, id_, dados, *, versao=None, quem='', manter_sessao=None):
    import database as db
    senha = _senha(dados.get('senha'))
    with transacao(conn):
        row = conn.execute('SELECT * FROM usuarios WHERE id=?', (id_,)).fetchone()
        if not row:
            raise NotFoundError('Usuário não encontrado.')
        if versao is not None and versao != versao_usuario(conn, id_):
            raise ValidationError('Este usuário mudou após a abertura do formulário. Reabra os dados atuais antes de salvar.')
        atual = dict(row)
        novos = _normalizar(conn, dados, atual)
        if atual['role'] == 'admin' and atual['ativo'] == 1 and (novos['role'] != 'admin' or not novos['ativo']):
            if conn.execute("SELECT COUNT(*) FROM usuarios WHERE role='admin' AND ativo=1").fetchone()[0] <= 1:
                raise ValidationError('Não é possível rebaixar ou desativar o último administrador ativo.')
        alterados = [k for k, valor in novos.items() if atual.get(k) != valor]
        if senha:
            h, salt = db._hash_pwd(senha)
            novos.update(senha_hash=h, salt=salt)
            alterados.append('senha')
        if not alterados:
            return
        conn.execute(f"UPDATE usuarios SET {','.join(k+'=?' for k in novos)} WHERE id=?", [*novos.values(), id_])
        # Preserva somente a sessão atual do próprio administrador. A alteração
        # e a revogação das demais sessões fazem parte da mesma transação.
        conn.execute('DELETE FROM user_sessions WHERE user_id=? AND session_token!=?', (id_, manter_sessao or ''))
        _auditar(conn, 'USUARIO_EDITADO', id_, quem, alterados)


def excluir(conn, id_):
    with transacao(conn):
        row = conn.execute('SELECT role FROM usuarios WHERE id=?', (id_,)).fetchone()
        if not row or row['role'] == 'admin':
            return False
        conn.execute('DELETE FROM user_sessions WHERE user_id=?', (id_,))
        conn.execute('DELETE FROM usuarios WHERE id=?', (id_,))
        return True


def aprovar_pendente(conn, pendente_id, quem=''):
    with transacao(conn):
        row = conn.execute('SELECT * FROM usuarios_pendentes WHERE id=?', (pendente_id,)).fetchone()
        if not row:
            return False
        if conn.execute('SELECT 1 FROM usuarios WHERE username=?', (row['username'],)).fetchone():
            # Mantém a solicitação para o administrador conferir o conflito.
            return False
        dados = {'username': row['username'], 'nome': row['nome'], 'senha_hash': row['senha_hash'],
                 'salt': row['salt'], 'role': 'user', 'ativo': 1,
                 'created_at': agora_br().isoformat(timespec='seconds'), **{p: 0 for p in PERMISSOES}}
        id_ = conn.execute(f"INSERT INTO usuarios ({','.join(dados)}) VALUES ({','.join('?' for _ in dados)})", list(dados.values())).lastrowid
        conn.execute('DELETE FROM usuarios_pendentes WHERE id=?', (pendente_id,))
        _auditar(conn, 'ACESSO_APROVADO', id_, quem)
        return True


def solicitar_acesso(conn, nome, username, senha):
    import database as db
    nome, username = str(nome or '').strip(), str(username or '').strip().lower()
    if not nome or len(nome) > 200:
        return False, 'Informe o nome com até 200 caracteres.'
    if not re.fullmatch(r'[a-z0-9._-]{3,32}', username):
        return False, 'Nome de usuário inválido: use 3 a 32 caracteres (letras, números, . _ -).'
    try:
        senha = _senha(senha, obrigatoria=True)
    except ValidationError as error:
        return False, str(error)
    with transacao(conn):
        existe = conn.execute('SELECT 1 FROM usuarios WHERE username=?', (username,)).fetchone()
        pendente = conn.execute('SELECT 1 FROM usuarios_pendentes WHERE username=?', (username,)).fetchone()
        if existe or pendente:
            return False, 'Nome de usuário já está em uso ou aguardando aprovação.'
        h, salt = db._hash_pwd(senha)
        conn.execute('INSERT INTO usuarios_pendentes(nome,username,senha_hash,salt,created_at) VALUES (?,?,?,?,?)',
                     (nome, username, h, salt, agora_br().isoformat(timespec='seconds')))
        return True, ''
