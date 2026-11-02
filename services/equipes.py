"""Cadastro e composição de equipes em uma única transação."""
from exceptions import ValidationError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao


def ensure_schema(conn, add_column):
    add_column(conn, 'equipes', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS equipes_incrementar_versao
        AFTER UPDATE OF nome,encarregado_id,observacoes,ativo ON equipes
        WHEN NEW.versao=OLD.versao
        BEGIN UPDATE equipes SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    for evento, referencia in [('INSERT','NEW'), ('DELETE','OLD')]:
        conn.execute(f'''CREATE TRIGGER IF NOT EXISTS equipe_membros_versao_{evento.lower()}
            AFTER {evento} ON equipe_membros
            BEGIN UPDATE equipes SET versao=versao+1 WHERE id={referencia}.equipe_id; END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS equipe_membros_versao_update
        AFTER UPDATE ON equipe_membros BEGIN
        UPDATE equipes SET versao=versao+1 WHERE id IN (OLD.equipe_id,NEW.equipe_id); END''')


def _id(valor):
    texto = str(valor).strip()
    if (not texto.isascii() or not texto.isdecimal() or len(texto) > 19
            or not 0 < int(texto) <= 9223372036854775807):
        raise ValidationError('Selecione funcionários válidos para a equipe.')
    return int(texto)


def _dados(dados):
    nome = str(dados.get('nome') or '').strip()
    observacoes = str(dados.get('observacoes') or '').strip()
    if not nome or len(nome) > 200:
        raise ValidationError('Informe o nome da equipe com até 200 caracteres.')
    if len(observacoes) > 3000:
        raise ValidationError('Use até 3.000 caracteres nas observações.')
    ativo = dados.get('ativo', 1)
    if ativo not in (0, 1, '0', '1', 'on', False, True):
        raise ValidationError('Situação da equipe inválida.')
    encarregado = dados.get('encarregado_id')
    return {'nome':nome, 'observacoes':observacoes,
            'ativo':int(ativo in (1, '1', 'on', True)),
            'encarregado_id':None if encarregado in (None, '') else _id(encarregado)}


def _membros(valores):
    if len(valores) > 500:
        raise ValidationError('Selecione até 500 integrantes por equipe.')
    ids = [_id(v) for v in valores]
    if len(ids) != len(set(ids)):
        raise ValidationError('Há integrantes repetidos. Confira a seleção da equipe.')
    return ids


def _funcionario(conn, fid, existente=False):
    row = conn.execute('SELECT status,excluido_em FROM funcionarios WHERE id=?', (fid,)).fetchone()
    if not row:
        raise ValidationError('Um funcionário selecionado não existe mais. Confira a equipe.')
    if (row['status'] != 'Ativo' or row['excluido_em']) and not existente:
        raise ValidationError('Novos integrantes e encarregados devem ser funcionários ativos.')


def criar(conn, dados, membros_ids=None, chave=None):
    dados, membros = _dados(dados), _membros(membros_ids or [])
    payload = ['criar_equipe', dados, membros]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        for fid in set(membros + ([dados['encarregado_id']] if dados['encarregado_id'] else [])):
            _funcionario(conn, fid)
        eid = conn.execute('INSERT INTO equipes(nome,observacoes,ativo,encarregado_id) VALUES (?,?,?,?)',
                           [dados[c] for c in ('nome','observacoes','ativo','encarregado_id')]).lastrowid
        conn.executemany('INSERT INTO equipe_membros(equipe_id,funcionario_id) VALUES (?,?)',
                         [(eid,fid) for fid in membros])
        confirmar_operacao(conn, chave, payload, {'id':eid})
        return eid


def editar(conn, id_, dados, membros_ids=None, versao=None):
    with transacao(conn):
        row = conn.execute('SELECT * FROM equipes WHERE id=?', (id_,)).fetchone()
        if not row:
            raise ValidationError('Equipe não encontrada. Atualize a lista.')
        conferir_versao(row['versao'], versao)
        novos = _dados({**dict(row), **dados})
        atuais = {r[0] for r in conn.execute('SELECT funcionario_id FROM equipe_membros WHERE equipe_id=? AND ativo=1', (id_,))}
        membros = _membros(membros_ids) if membros_ids is not None else sorted(atuais)
        for fid in membros:
            _funcionario(conn, fid, fid in atuais)
        if novos['encarregado_id']:
            _funcionario(conn, novos['encarregado_id'], novos['encarregado_id'] == row['encarregado_id'])
        conn.execute('UPDATE equipes SET nome=?,observacoes=?,ativo=?,encarregado_id=? WHERE id=?',
                     [novos[c] for c in ('nome','observacoes','ativo','encarregado_id')] + [id_])
        if membros_ids is not None:
            conn.execute('UPDATE equipe_membros SET ativo=0 WHERE equipe_id=?', (id_,))
            for fid in membros:
                anterior = conn.execute('SELECT id FROM equipe_membros WHERE equipe_id=? AND funcionario_id=? ORDER BY id LIMIT 1', (id_,fid)).fetchone()
                if anterior:
                    conn.execute('UPDATE equipe_membros SET ativo=1 WHERE id=?', (anterior['id'],))
                else:
                    conn.execute('INSERT INTO equipe_membros(equipe_id,funcionario_id) VALUES (?,?)', (id_,fid))


def excluir(conn, id_, quem=''):
    import database as db
    with transacao(conn):
        snapshot = db._snapshot(conn, 'equipes', 'id=?', (id_,), children=[('equipe_membros','equipe_id')])
        if not snapshot:
            raise ValidationError('Equipe não encontrada. Atualize a lista.')
        if conn.execute('''SELECT 1 FROM diarios WHERE equipe_id=?
                UNION ALL SELECT 1 FROM obras WHERE equipe_id=? LIMIT 1''', (id_,id_)).fetchone():
            raise ValidationError('Equipe vinculada a diário ou obra. desative em vez de excluir.')
        from services.vinculos_arquivados import possui_vinculo
        if possui_vinculo(conn,('obra','diario'),'equipe_id',id_):
            raise ValidationError('Equipe vinculada a um registro na lixeira. Desative em vez de excluir para preservar a restauração.')
        db.arquivar(conn, 'equipe', id_, snapshot['pai']['nome'], snapshot, quem)
        conn.execute('DELETE FROM equipe_membros WHERE equipe_id=?', (id_,))
        conn.execute('DELETE FROM equipes WHERE id=?', (id_,))


def restaurar_arquivo(conn, snapshot):
    import database as db
    with transacao(conn, commit=False):
        if snapshot.get('_tabela') != 'equipes' or not isinstance(snapshot.get('pai'), dict):
            raise ValidationError('Arquivo de equipe inválido. Confira a restauração.')
        pai = dict(snapshot['pai'])
        id_ = _id(pai.get('id'))
        if conn.execute('SELECT 1 FROM equipes WHERE id=?', (id_,)).fetchone():
            raise ValidationError('Já existe uma equipe com a identificação original. Nenhum cadastro foi substituído.')
        if pai.get('encarregado_id'):
            _funcionario(conn, _id(pai['encarregado_id']), existente=True)
        membros = snapshot.get('filhos', {}).get('equipe_membros', [])
        for membro in membros:
            if membro.get('equipe_id') != id_:
                raise ValidationError('O arquivo contém integrante de outra equipe. Confira a restauração.')
            mid = _id(membro.get('id'))
            if conn.execute('SELECT 1 FROM equipe_membros WHERE id=?', (mid,)).fetchone():
                raise ValidationError('Já existe um vínculo com a identificação arquivada. Confira o conflito antes de restaurar.')
            if membro.get('ativo', 1):
                _funcionario(conn, _id(membro.get('funcionario_id')), existente=True)
        pai['versao'] = int(pai.get('versao', 0)) + 1
        for tabela, registros in [('equipes',[pai]), ('equipe_membros',membros)]:
            for registro in registros:
                campos = ','.join(db._safe_ident(c) for c in registro)
                parametros = ','.join('?' for _ in registro)
                conn.execute(f'INSERT INTO {tabela} ({campos}) VALUES ({parametros})', list(registro.values()))
        return id_
