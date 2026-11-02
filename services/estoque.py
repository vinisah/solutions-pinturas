"""Cadastro, saldo e histórico de estoque; cada alteração é uma transação."""
from brasil import agora_br, parse_numero, numero_br
from exceptions import ValidationError
from .transacoes import transacao, resultado_anterior, confirmar_operacao
from . import fotos_estoque

DETALHES = {
    'marca': ('Marca', 80), 'modelo': ('Modelo / referência', 100),
    'codigo_interno': ('Código interno', 40), 'codigo_barras': ('Código de barras', 64),
    'localizacao': ('Localização', 120), 'especificacoes': ('Especificações', 1000),
}


def ensure_schema(conn, add_column):
    add_column(conn, 'estoque', 'versao', 'INTEGER NOT NULL DEFAULT 0')
    for column in (*DETALHES, 'foto_arquivo'):
        add_column(conn, 'estoque', column, "TEXT NOT NULL DEFAULT ''")
    conn.execute('''CREATE TRIGGER IF NOT EXISTS estoque_detalhes_incrementa_versao
        AFTER UPDATE OF marca,modelo,codigo_interno,codigo_barras,localizacao,especificacoes,foto_arquivo ON estoque
        WHEN NEW.versao=OLD.versao
        BEGIN UPDATE estoque SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    for column, ddl in (('saldo_anterior', 'REAL'), ('saldo_posterior', 'REAL'),
                        ('pedido_id', 'INTEGER'), ('pedido_item_id', 'INTEGER'),
                        ('kit_retirada_id', 'INTEGER'),
                        ('unidade_snapshot', "TEXT DEFAULT ''")):
        add_column(conn, 'estoque_movimentos', column, ddl)
    conn.execute('''CREATE TABLE IF NOT EXISTS operacoes_confirmadas (
        chave TEXT PRIMARY KEY, assinatura TEXT NOT NULL, resultado TEXT NOT NULL,
        criado_em TEXT NOT NULL)''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS estoque_incrementa_versao
        AFTER UPDATE OF quantidade,produto,categoria,unidade,estoque_min,preco_unit,
            fornecedor,observacoes,epi,ca,tipo_item,tamanho ON estoque
        WHEN NEW.versao=OLD.versao
        BEGIN UPDATE estoque SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_estmov_pedido ON estoque_movimentos(pedido_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_estmov_kit ON estoque_movimentos(kit_retirada_id)')
    conn.commit()


def numero(value, label='Quantidade', *, positivo=False):
    try:
        n = parse_numero(value)
    except ValueError:
        raise ValidationError(f'{label}: informe um número válido, como 10,50.') from None
    if n < 0 or n > 1_000_000 or (positivo and n == 0):
        minimum = 'maior que zero' if positivo else 'maior ou igual a zero'
        raise ValidationError(f'{label} deve ser {minimum} e até 1.000.000.')
    return n


def tipo_item(item):
    category = (item.get('categoria') or '').strip().casefold()
    if item.get('epi') or category == 'epi':
        return 'EPI'
    if category in ('uniforme', 'uniformes'):
        return 'Uniforme'
    return item.get('tipo_item') or 'Estoque'


def _item(conn, id_):
    row = conn.execute('SELECT * FROM estoque WHERE id=?', (id_,)).fetchone()
    if not row:
        raise ValidationError('Item não encontrado.')
    return dict(row)


def _versao(item, expected):
    if expected is None:
        return
    try:
        valid = int(expected) == item['versao']
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValidationError('Este item foi alterado após a abertura do formulário. Confira os dados atuais antes de salvar.')


def _preparar(dados, *, preservar_preco=False):
    import database as db
    dados = db._prepara_item_estoque(dados)
    for field, (label, limit) in DETALHES.items():
        value = str(dados.get(field) or '').strip()
        if len(value) > limit or any(ord(c) < 32 and c not in '\n\r\t' for c in value):
            raise ValidationError(f'{label}: use até {limit} caracteres válidos.')
        dados[field] = value.upper() if field == 'codigo_interno' else value
    for field, label in [('quantidade', 'Quantidade'), ('estoque_min', 'Estoque mínimo')]:
        dados[field] = numero(dados.get(field) if dados.get(field) not in (None, '') else 0, label)
    if not preservar_preco:
        valor = dados.get('preco_unit')
        dados['preco_unit'] = None if valor is None or (isinstance(valor, str) and not valor.strip()) else numero(valor, 'Preço unitário')
    return dados


def _validar_codigo(conn, dados, id_=0):
    code = dados.get('codigo_interno')
    if code and conn.execute('SELECT 1 FROM estoque WHERE codigo_interno=? AND id<>?', (code, id_)).fetchone():
        raise ValidationError('Este código interno já pertence a outro item. Use um código diferente.')


def _validar_foto(dados, foto, remover_foto, pasta):
    if foto is not None and remover_foto:
        raise ValidationError('Escolha uma nova foto ou marque a remoção da foto atual, não as duas opções.')
    if foto is not None:
        if tipo_item(dados) != 'Estoque':
            raise ValidationError('A foto deste formulário é para materiais de Estoque. Para EPI, use a ficha do equipamento.')
        if not pasta:
            raise ValidationError('Armazenamento de fotos indisponível.')


def _historico(conn, item, tipo, quantidade, antes, depois, usuario, origem, referencia,
               *, obra_id=None, funcionario=None, pedido_id=None, pedido_item_id=None, kit_retirada_id=None):
    kind = tipo_item(item)
    person = dict(funcionario or {})
    from services.custos import valor_legivel
    legivel = valor_legivel(item.get('preco_unit'))
    price = float(legivel) if legivel is not None else None
    conn.execute('''INSERT INTO estoque_movimentos
        (estoque_id,produto,tipo,quantidade,origem,referencia,usuario,timestamp,
        obra_id,funcionario_id,valor_unit,valor_total,ca,item_tipo,item_tamanho,
        funcionario_nome,funcionario_funcao,saldo_anterior,saldo_posterior,
        pedido_id,pedido_item_id,unidade_snapshot,kit_retirada_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (item['id'], item['produto'], tipo, quantidade, origem, referencia, usuario,
         agora_br().isoformat(timespec='seconds'), obra_id, person.get('id'), price,
         (round(price * quantidade, 2) if price is not None else None) if tipo == 'Saída' else 0,
         item.get('ca', '') if kind == 'EPI' else '', kind,
         item.get('tamanho', '') if kind in ('EPI', 'Uniforme') else '',
         person.get('nome', ''), person.get('funcao', ''), antes, depois,
         pedido_id, pedido_item_id, item.get('unidade', 'UN'), kit_retirada_id))


def criar(conn, dados, *, usuario='Sistema', chave=None, foto=None, pasta_fotos=None):
    import database as db
    prepared = _preparar(dados)
    _validar_foto(prepared, foto, False, pasta_fotos)
    payload = ['criar', prepared, usuario, fotos_estoque.assinatura(foto)]
    criados = []
    try:
        with transacao(conn):
            previous = resultado_anterior(conn, chave, payload)
            if previous is not None:
                return previous['id']
            _validar_codigo(conn, prepared)
            columns = [f[0] for f in db._ESTOQUE_FIELDS]
            values = [prepared.get('preco_unit') if f[0]=='preco_unit' else db._val(prepared, f[1], f[2]) for f in db._ESTOQUE_FIELDS]
            if foto is not None:
                columns.append('foto_arquivo')
                values.append(fotos_estoque.gravar(pasta_fotos, foto, criados))
            cur = conn.execute(f"INSERT INTO estoque({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", values)
            id_ = cur.lastrowid
            item = _item(conn, id_)
            _historico(conn, item, 'Saldo inicial', item['quantidade'], 0, item['quantidade'],
                       usuario, 'Cadastro', 'Saldo informado no cadastro inicial')
            confirmar_operacao(conn, chave, payload, {'id': id_})
    except Exception:
        fotos_estoque.desfazer(criados)
        raise
    return id_


def editar(conn, id_, dados, *, usuario='Sistema', versao=None, chave=None,
           foto=None, remover_foto=False, pasta_fotos=None):
    import database as db
    payload = ['editar', id_, dados, usuario, versao, fotos_estoque.assinatura(foto), remover_foto]
    criados = []
    try:
        with transacao(conn):
            if resultado_anterior(conn, chave, payload) is not None:
                return
            item = _item(conn, id_)
            _versao(item, versao)
            if 'quantidade' in dados and numero(dados['quantidade']) != float(item['quantidade']):
                raise ValidationError('Para alterar o saldo, use Entrada, Saída ou Ajustar saldo. O cadastro não altera quantidades.')
            prepared = _preparar({**item, **dados, 'quantidade': item['quantidade']},
                                 preservar_preco='preco_unit' not in dados)
            _validar_foto(prepared, foto, remover_foto, pasta_fotos)
            _validar_codigo(conn, prepared, id_)
            if prepared.get('unidade') != item.get('unidade') and (
                item['quantidade'] or conn.execute('SELECT 1 FROM estoque_movimentos WHERE estoque_id=? LIMIT 1', (id_,)).fetchone()
            ):
                raise ValidationError('Item com histórico não pode mudar de unidade. Cadastre um novo item para outra unidade.')
            fields = [f for f in db._ESTOQUE_FIELDS if f[0] != 'quantidade']
            values = [prepared.get('preco_unit') if f[0]=='preco_unit' else db._val(prepared, f[1], f[2]) for f in fields]
            if foto is not None or remover_foto:
                fields.append(('foto_arquivo', 'foto_arquivo', ''))
                values.append(fotos_estoque.gravar(pasta_fotos, foto, criados) if foto is not None else '')
            changed = [f[0] for f, value in zip(fields, values) if item.get(f[0]) != value]
            if changed:
                conn.execute('UPDATE estoque SET '+','.join(f'{f[0]}=?' for f in fields)+' WHERE id=?', [*values, id_])
                details = '; '.join(f'{name}: {item.get(name, "")} → {prepared.get(name, "")}' for name in changed if name != 'foto_arquivo')
                if 'foto_arquivo' in changed:
                    details += ('; ' if details else '') + ('Foto removida do catálogo' if remover_foto else 'Foto do produto atualizada')
                _historico(conn, _item(conn, id_), 'Cadastro', 0, item['quantidade'], item['quantidade'],
                           usuario, 'Edição cadastral', details)
            confirmar_operacao(conn, chave, payload, {'id': id_})
    except Exception:
        fotos_estoque.desfazer(criados)
        raise


def ajustar(conn, id_, quantidade, motivo, usuario, *, versao, chave=None):
    target = numero(quantidade, 'Saldo contado')
    motivo = (motivo or '').strip()
    if not 5 <= len(motivo) <= 500:
        raise ValidationError('Explique o motivo do ajuste em 5 a 500 caracteres.')
    payload = ['ajustar', id_, target, motivo, usuario, versao]
    with transacao(conn):
        if resultado_anterior(conn, chave, payload) is not None:
            return
        item = _item(conn, id_)
        _versao(item, versao)
        before = float(item['quantidade'])
        if before == target:
            raise ValidationError('O saldo contado é igual ao atual. Nenhum ajuste é necessário.')
        conn.execute('UPDATE estoque SET quantidade=? WHERE id=?', (target, id_))
        _historico(conn, item, 'Ajuste', round(target-before, 8), before, target, usuario,
                   'Conferência física', motivo)
        confirmar_operacao(conn, chave, payload, {'id': id_})


def movimentar(conn, id_, quantidade, origem, referencia, usuario, *, saida=False,
               commit=True, obra_id=None, funcionario_id=None, chave=None,
               pedido_id=None, pedido_item_id=None, kit_retirada_id=None):
    import database as db
    try:
        amount = numero(quantidade, positivo=True)
        payload = ['saida' if saida else 'entrada', id_, amount, origem, referencia,
                   usuario, obra_id, funcionario_id, pedido_id, pedido_item_id]
        if kit_retirada_id is not None:
            payload.extend(['kit', kit_retirada_id])
        with transacao(conn, commit=commit):
            if resultado_anterior(conn, chave, payload) is not None:
                return True, 'Operação já registrada; o saldo não foi movimentado novamente.'
            item = _item(conn, id_)
            person = None
            if saida and tipo_item(item) in ('EPI', 'Uniforme'):
                if not db._funcionario_id_valida(conn, funcionario_id):
                    raise ValidationError(f'Selecione o funcionário que recebeu o {tipo_item(item)}.')
                person = conn.execute('SELECT id,nome,funcao FROM funcionarios WHERE id=?', (funcionario_id,)).fetchone()
                if tipo_item(item) == 'EPI' and not (item.get('ca') or '').strip():
                    raise ValidationError('Este EPI está sem CA. Cadastre o CA antes da entrega.')
                if tipo_item(item) == 'Uniforme' and not (item.get('tamanho') or '').strip():
                    raise ValidationError('Este uniforme está sem tamanho. Cadastre o tamanho antes da entrega.')
            if obra_id is not None and not db._obra_id_valida(conn, obra_id):
                raise ValidationError('Obra não encontrada. Selecione uma obra válida.')
            before = float(item['quantidade'])
            after = round(before + (-amount if saida else amount), 8)
            if after < 0:
                raise ValidationError(f"Estoque insuficiente ({numero_br(before)} {item['unidade']}).")
            if after > 1_000_000:
                raise ValidationError('A entrada ultrapassa o saldo máximo de 1.000.000 por item.')
            conn.execute('UPDATE estoque SET quantidade=? WHERE id=?', (after, id_))
            _historico(conn, item, 'Saída' if saida else 'Entrada', amount, before, after,
                       usuario, origem, referencia, obra_id=obra_id, funcionario=person,
                       pedido_id=pedido_id, pedido_item_id=pedido_item_id, kit_retirada_id=kit_retirada_id)
            confirmar_operacao(conn, chave, payload, {'id': id_})
        return True, ''
    except ValidationError as error:
        return False, str(error)
