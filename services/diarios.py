"""Operações compostas do diário de obra."""
import re
import json
from brasil import agora_br, parse_numero, data_iso
from constants import DIARIO_CLIMA, DIARIO_STATUS_AREA, DIARIO_TIPOS_PENDENCIA
from exceptions import ValidationError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao

FILHOS = ('diario_servicos', 'diario_efetivo', 'diario_materiais',
          'diario_pendencias', 'diario_fotos')


def consultar_eventos(conn, diario_id=None, antes=None):
    filtros, valores = [], []
    for valor, coluna in [(diario_id,'diario_id'),(antes,'id')]:
        if valor is None:
            continue
        texto = str(valor).strip()
        if not texto.isascii() or not texto.isdecimal() or len(texto)>19 or not 0<int(texto)<=9223372036854775807:
            raise ValidationError('Filtro de histórico inválido. Reabra a consulta.')
        filtros.append(coluna + ('<?' if coluna=='id' else '=?'))
        valores.append(int(texto))
    sql = 'SELECT * FROM diario_eventos'
    if filtros:
        sql += ' WHERE ' + ' AND '.join(filtros)
    rows = conn.execute(sql+' ORDER BY id DESC LIMIT 51',valores).fetchall()
    eventos = []
    for row in rows[:50]:
        evento = dict(row)
        evento['antes'] = json.loads(evento.pop('antes_json'))
        evento['depois'] = json.loads(evento.pop('depois_json'))
        eventos.append(evento)
    return eventos, len(rows)>50


def normalizar_cabecalho(dados):
    result = {}
    for campo in ('obra_id','setor_id','equipe_id'):
        valor = dados.get(campo)
        if campo != 'obra_id' and valor in (None,''):
            result[campo] = None
            continue
        texto = str(valor).strip()
        if (not texto.isascii() or not texto.isdecimal() or len(texto) > 19
                or not 0 < int(texto) <= 9223372036854775807):
            raise ValidationError('Selecione obra, setor e equipe válidos.')
        result[campo] = int(texto)
    try:
        result['data'] = data_iso(dados.get('data'), obrigatoria=True, campo='Data do diário')
    except ValueError as error:
        raise ValidationError(str(error)) from None
    for campo in ('hora_inicio','hora_fim'):
        valor = str(dados.get(campo) or '').strip()
        if valor and not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', valor):
            raise ValidationError('Informe horários no formato HH:MM, entre 00:00 e 23:59.')
        result[campo] = valor
    for campo, valores, padrao in [('clima',DIARIO_CLIMA,''),('status_area',DIARIO_STATUS_AREA,'Liberada')]:
        valor = dados.get(campo,padrao)
        if valor not in valores:
            raise ValidationError('Selecione opções válidas de clima e situação da área.')
        result[campo] = valor
    for campo, limite in [('equipe_nome',200),('resumo',5000),('equipamentos',3000),('dds_tema',1000),('obs_seguranca',3000)]:
        valor = str(dados.get(campo) or '').strip()
        if len(valor) > limite:
            raise ValidationError(f'{campo.replace("_", " ").capitalize()}: use até {limite} caracteres.')
        result[campo] = valor
    for campo in ('dds','epis','area_isolada','trabalho_altura','plataforma','andaime','escada','houve_incidente','sem_pendencias'):
        valor = dados.get(campo)
        if valor is None or valor == '':
            result[campo] = None if campo in ('dds','epis') else 0
        elif valor in (1,'1','on','sim','Sim',True):
            result[campo] = 1
        elif valor in (0,'0','não','Não','nao','Nao',False):
            result[campo] = 0
        else:
            raise ValidationError('Confira as respostas de segurança: use sim, não ou não informado quando disponível.')
    return result


def conferir_vinculos(conn, vals, anterior=None):
    if not conn.execute('SELECT 1 FROM obras WHERE id=?', (vals['obra_id'],)).fetchone():
        raise ValidationError('A obra selecionada não existe mais.')
    if vals['setor_id'] and not conn.execute('SELECT 1 FROM obra_setores WHERE id=? AND obra_id=?', (vals['setor_id'],vals['obra_id'])).fetchone():
        raise ValidationError('Selecione um setor pertencente à obra.')
    if vals['equipe_id']:
        equipe = conn.execute('SELECT nome,ativo FROM equipes WHERE id=?', (vals['equipe_id'],)).fetchone()
        if not equipe or (not equipe['ativo'] and (not anterior or anterior['equipe_id'] != vals['equipe_id'])):
            raise ValidationError('Selecione uma equipe ativa.')
        if not vals['equipe_nome']:
            vals['equipe_nome'] = equipe['nome']


def percentual_servico(valor):
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return None
    try:
        numero = parse_numero(valor)
    except ValueError:
        raise ValidationError('Percentual do serviço: informe um número de 0 a 100, como 50,5, ou deixe vazio.') from None
    if not 0 <= numero <= 100:
        raise ValidationError('Percentual do serviço deve estar entre 0 e 100.')
    return numero


def conferir_efetivo(conn, diario_id, efetivo):
    anteriores = {(r['funcionario_id'], r['nome']) for r in conn.execute(
        'SELECT funcionario_id,nome FROM diario_efetivo WHERE diario_id=?', (diario_id,))}
    for pos, pessoa in enumerate(efetivo, 1):
        fid = pessoa.get('funcionario_id')
        if not fid:
            continue
        # Um registro histórico continua legível mesmo após renomeação/inativação.
        if (fid, pessoa['nome']) in anteriores:
            continue
        cadastro = conn.execute('SELECT nome,status FROM funcionarios WHERE id=?', (fid,)).fetchone()
        if not cadastro:
            raise ValidationError(f'Efetivo, linha {pos}: funcionário não encontrado. Selecione novamente ou use nome avulso.')
        if cadastro['status'] != 'Ativo':
            raise ValidationError(f'Efetivo, linha {pos}: selecione um funcionário ativo para um novo vínculo.')
        if pessoa['nome'] != cadastro['nome'].strip():
            raise ValidationError(f'Efetivo, linha {pos}: o nome não corresponde ao funcionário. Remova a linha e selecione novamente; para outra pessoa, use nome avulso.')


def normalizar_itens(servicos, efetivo, materiais, pendencias):
    grupos = [
        ('Serviço','descricao',servicos,{'descricao':3000,'local':500,'obs':3000}),
        ('Efetivo','nome',efetivo,{'nome':200,'funcao':200,'hora_inicio':5,'hora_fim':5,'obs':3000}),
        ('Material','material',materiais,{'material':500,'quantidade':100,'unidade':50,'cor':100,'obs':3000}),
        ('Pendência','descricao',pendencias,{'descricao':3000,'responsavel':200,'prazo':10,'tipo':100,'status':30}),
    ]
    resultado = []
    for rotulo, principal, linhas, campos in grupos:
        if len(linhas) > 500:
            raise ValidationError(f'{rotulo}: use até 500 linhas por diário.')
        novos = []
        for pos, linha in enumerate(linhas,1):
            item = dict(linha)
            for campo, limite in campos.items():
                item[campo] = str(item.get(campo) or '').strip()
                if len(item[campo]) > limite:
                    raise ValidationError(f'{rotulo}, linha {pos}: {campo} deve ter até {limite} caracteres.')
            if not item[principal]:
                relevantes = set(campos) - {principal,'tipo','status'}
                relevantes.update({'percentual','funcionario_id'} & set(item))
                if any(item.get(c) is not None and str(item[c]).strip() != '' for c in relevantes):
                    raise ValidationError(f'{rotulo}, linha {pos}: preencha {principal} ou limpe toda a linha.')
                continue
            if rotulo == 'Serviço':
                item['percentual'] = percentual_servico(item.get('percentual'))
            elif rotulo == 'Efetivo':
                for campo in ('hora_inicio','hora_fim'):
                    if item[campo] and not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',item[campo]):
                        raise ValidationError(f'Efetivo, linha {pos}: informe horário válido em HH:MM.')
                fid = item.get('funcionario_id')
                if fid not in (None,''):
                    texto = str(fid).strip()
                    if not texto.isascii() or not texto.isdecimal() or len(texto)>19 or not 0<int(texto)<=9223372036854775807:
                        raise ValidationError(f'Efetivo, linha {pos}: funcionário inválido.')
                    item['funcionario_id'] = int(texto)
            elif rotulo == 'Pendência':
                item['tipo'] = item['tipo'] or 'Outro'
                item['status'] = item['status'] or 'Aberta'
                if item['tipo'] not in DIARIO_TIPOS_PENDENCIA or item['status'] not in ('Aberta','Em andamento','Resolvida','Cancelada'):
                    raise ValidationError(f'Pendência, linha {pos}: selecione tipo e situação válidos.')
                try:
                    item['prazo'] = data_iso(item['prazo'],campo='Prazo da pendência')
                except ValueError as error:
                    raise ValidationError(str(error)) from None
            novos.append(item)
        resultado.append(novos)
    return resultado


def ensure_schema(conn, add_column=None):
    if add_column is not None:
        add_column(conn, 'diarios', 'versao', 'INTEGER NOT NULL DEFAULT 0')
        conn.execute('''CREATE TABLE IF NOT EXISTS diario_eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT, diario_id INTEGER NOT NULL,
            acao TEXT NOT NULL, usuario TEXT NOT NULL, criado_em TEXT NOT NULL,
            observacao TEXT NOT NULL DEFAULT '', antes_json TEXT NOT NULL,
            depois_json TEXT NOT NULL)''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_diario_eventos ON diario_eventos(diario_id,id)')
        conn.execute('''CREATE TRIGGER IF NOT EXISTS diarios_incrementar_versao
            AFTER UPDATE ON diarios WHEN NEW.versao=OLD.versao
            BEGIN UPDATE diarios SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
        for tabela in FILHOS:
            for evento, referencia in [('INSERT','NEW'),('DELETE','OLD')]:
                conn.execute(f'''CREATE TRIGGER IF NOT EXISTS {tabela}_versao_{evento.lower()}
                    AFTER {evento} ON {tabela} BEGIN
                    UPDATE diarios SET versao=versao+1 WHERE id={referencia}.diario_id; END''')
            conn.execute(f'''CREATE TRIGGER IF NOT EXISTS {tabela}_versao_update
                AFTER UPDATE ON {tabela} BEGIN
                UPDATE diarios SET versao=versao+1 WHERE id IN (OLD.diario_id,NEW.diario_id); END''')
    conn.execute('CREATE TABLE IF NOT EXISTS diarios_sequencias (ano INTEGER PRIMARY KEY, ultimo INTEGER NOT NULL)')
    rows = conn.execute('''SELECT numero FROM diarios UNION ALL
        SELECT json_extract(CASE WHEN json_valid(snapshot_json) THEN snapshot_json ELSE '{}' END,
                            '$.pai.numero') FROM lixeira WHERE tipo='diario' ''')
    maximos = {}
    for row in rows:
        match = re.fullmatch(r'DIA-([0-9]{4})-([0-9]{1,18})', str(row[0] or ''))
        if match:
            ano, numero = map(int, match.groups())
            maximos[ano] = max(maximos.get(ano,0), numero)
    conn.executemany('''INSERT INTO diarios_sequencias(ano,ultimo) VALUES (?,?)
        ON CONFLICT(ano) DO UPDATE SET ultimo=MAX(ultimo,excluded.ultimo)''', maximos.items())


def reservar_numero(conn):
    # Chamado dentro da transação que insere o diário.
    ensure_schema(conn)
    ano = agora_br().year
    conn.execute('INSERT OR IGNORE INTO diarios_sequencias(ano,ultimo) VALUES (?,0)', (ano,))
    conn.execute('UPDATE diarios_sequencias SET ultimo=ultimo+1 WHERE ano=?', (ano,))
    numero = conn.execute('SELECT ultimo FROM diarios_sequencias WHERE ano=?', (ano,)).fetchone()[0]
    return f'DIA-{ano}-{numero:04d}'


def criar(conn, dados, responsavel, *, commit=True):
    import database as db
    if not dados.get('obra_id'):
        raise ValidationError('Selecione a obra.')
    if not (dados.get('data') or '').strip():
        raise ValidationError('Informe a data do diário.')
    vals = db._diario_row_vals(dados)
    with transacao(conn, commit=commit):
        conferir_vinculos(conn, vals)
        numero = reservar_numero(conn)
        campos = ('numero', *db._DIARIO_CAMPOS, 'status', 'responsavel', 'criado_em', 'atualizado_em')
        agora = agora_br().isoformat(timespec='seconds')
        valores = [numero, *[vals[c] for c in db._DIARIO_CAMPOS], 'Rascunho', responsavel, agora, agora]
        return conn.execute(f"INSERT INTO diarios ({','.join(campos)}) VALUES ({','.join('?' for _ in campos)})", valores).lastrowid


def salvar(conn, dados, filhos, responsavel='', id_=None, *, chave=None, versao=None):
    """Confirma cabeçalho e quatro grupos editáveis, ou desfaz tudo."""
    import database as db
    payload = ['salvar_diario', id_, {c:dados.get(c) for c in db._DIARIO_CAMPOS}, filhos, responsavel, versao]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return anterior['id']
        if id_ is None:
            id_ = criar(conn, dados, responsavel, commit=False)
        else:
            atual = conn.execute('SELECT versao FROM diarios WHERE id=?', (id_,)).fetchone()
            if not atual:
                raise ValidationError('Diário não encontrado. Reabra a lista.')
            conferir_versao(atual['versao'], versao)
            db.update_diario(conn, id_, dados, commit=False)
        db.replace_diario_filhos(conn, id_, *filhos, commit=False)
        confirmar_operacao(conn, chave, payload, {'id':id_})
        return id_


def transicionar(conn, id_, acao, quem='', obs='', *, versao=None, chave=None):
    import database as db
    if acao not in ('Enviar','Aprovar','Pedir correção'):
        raise ValidationError('Ação de diário inválida.')
    obs = str(obs or '').strip()
    if len(obs) > 3000:
        raise ValidationError('Use até 3.000 caracteres na observação da revisão.')
    if acao == 'Pedir correção' and not obs:
        raise ValidationError('Informe o motivo para pedir correção.')
    payload = ['transicao_diario',id_,acao,quem,obs,versao]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['status']
        antes = db.get_diario(conn,id_)
        if not antes:
            raise ValidationError('Diário não encontrado.')
        conferir_versao(antes['versao'],versao)
        permitidos = ('Rascunho','Correção') if acao == 'Enviar' else ('Enviado',)
        if antes['status'] not in permitidos:
            raise ValidationError('A situação do diário mudou ou não permite esta ação. Reabra e confira.')
        agora = agora_br().isoformat(timespec='seconds')
        if acao == 'Enviar':
            faltas = db.validar_envio_diario(conn,id_)
            if faltas:
                raise ValidationError('Não é possível enviar. Falta: ' + '; '.join(faltas))
            status = 'Enviado'
            conn.execute('UPDATE diarios SET status=?,atualizado_em=? WHERE id=?',(status,agora,id_))
        elif acao == 'Aprovar':
            status = 'Aprovado'
            conn.execute('UPDATE diarios SET status=?,aprovado_por=?,data_aprovacao=?,obs_revisao=?,atualizado_em=? WHERE id=?',
                         (status,quem,agora,obs,agora,id_))
        else:
            status = 'Correção'
            conn.execute('UPDATE diarios SET status=?,obs_revisao=?,atualizado_em=? WHERE id=?',
                         (status,(quem+': '+obs).strip(': '),agora,id_))
        depois = db.get_diario(conn,id_)
        conn.execute('''INSERT INTO diario_eventos(diario_id,acao,usuario,criado_em,observacao,antes_json,depois_json)
            VALUES (?,?,?,?,?,?,?)''',(id_,acao,quem,agora,obs,json.dumps(antes,ensure_ascii=False),json.dumps(depois,ensure_ascii=False)))
        confirmar_operacao(conn,chave,payload,{'status':status})
        return status


def duplicar(conn, id_, responsavel, *, versao=None, chave=None):
    import database as db
    payload = ['duplicar_diario',id_,responsavel,versao]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['id']
        origem = db.get_diario(conn,id_)
        if not origem:
            raise ValidationError('Diário de origem não encontrado.')
        conferir_versao(origem['versao'],versao)
        novo_id = db._duplicar_diario(conn,id_,responsavel)
        novo = db.get_diario(conn,novo_id)
        conn.execute('''INSERT INTO diario_eventos(diario_id,acao,usuario,criado_em,observacao,antes_json,depois_json)
            VALUES (?,'Duplicação',?,?,?,?,?)''', (novo_id,responsavel,agora_br().isoformat(timespec='seconds'),
                'Criado a partir do diário ' + str(origem['numero']),
                json.dumps(origem,ensure_ascii=False),json.dumps(novo,ensure_ascii=False)))
        confirmar_operacao(conn,chave,payload,{'id':novo_id})
        return novo_id


def excluir(conn, id_, quem='', *, versao=None, chave=None):
    import database as db
    payload = ['excluir_diario',id_,quem,versao]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior
        snapshot = db._snapshot(conn, 'diarios', 'id=?', (id_,),
                                children=[(t,'diario_id') for t in FILHOS])
        if not snapshot:
            raise ValidationError('Diário não encontrado.')
        pai = snapshot['pai']
        conferir_versao(pai['versao'],versao)
        if pai['status'] == 'Aprovado':
            raise ValidationError('Diário aprovado não pode ser excluído (registro da obra).')
        db.arquivar(conn, 'diario', id_, pai['numero'] or ('#' + str(id_)), snapshot, quem)
        for tabela in FILHOS:
            conn.execute(f'DELETE FROM {tabela} WHERE diario_id=?', (id_,))
        conn.execute('DELETE FROM diarios WHERE id=?', (id_,))
        resultado = {'id':id_, 'numero':pai['numero']}
        confirmar_operacao(conn,chave,payload,resultado)
        return resultado


def restaurar_arquivo(conn, snapshot):
    import database as db
    with transacao(conn, commit=False):
        if snapshot.get('_tabela') != 'diarios' or not isinstance(snapshot.get('pai'), dict):
            raise ValidationError('Arquivo de diário inválido. Confira a restauração.')
        pai = dict(snapshot['pai'])
        id_ = pai.get('id')
        if type(id_) is not int or not 0 < id_ <= 9223372036854775807:
            raise ValidationError('Arquivo sem identificação válida do diário.')
        if conn.execute('SELECT 1 FROM diarios WHERE id=? OR numero=?', (id_,pai.get('numero'))).fetchone():
            raise ValidationError('Já existe um diário com a identificação ou número original. Nenhum registro foi substituído.')
        if not conn.execute('SELECT 1 FROM obras WHERE id=?',(pai.get('obra_id'),)).fetchone():
            raise ValidationError('Restaure a obra vinculada antes de recuperar este diário.')
        if pai.get('setor_id') and not conn.execute('SELECT 1 FROM obra_setores WHERE id=? AND obra_id=?', (pai['setor_id'],pai['obra_id'])).fetchone():
            raise ValidationError('O setor original não existe nesta obra. Confira a restauração do diário.')
        if pai.get('equipe_id') and not conn.execute('SELECT 1 FROM equipes WHERE id=?',(pai['equipe_id'],)).fetchone():
            raise ValidationError('Restaure a equipe vinculada antes de recuperar este diário.')
        filhos = snapshot.get('filhos') or {}
        for tabela in FILHOS:
            for registro in filhos.get(tabela, []):
                rid = registro.get('id')
                if registro.get('diario_id') != id_ or type(rid) is not int or not 0 < rid <= 9223372036854775807:
                    raise ValidationError('O arquivo contém registro de outro diário ou sem identificação válida.')
                if conn.execute(f'SELECT 1 FROM {tabela} WHERE id=?', (rid,)).fetchone():
                    raise ValidationError('Conflito em um registro arquivado do diário. Nenhuma parte foi restaurada.')
        pai['versao'] = int(pai.get('versao',0)) + 1
        for tabela, registros in [('diarios',[pai])] + [(t,filhos.get(t,[])) for t in FILHOS]:
            for registro in registros:
                campos = ','.join(db._safe_ident(c) for c in registro)
                parametros = ','.join('?' for _ in registro)
                conn.execute(f'INSERT INTO {tabela} ({campos}) VALUES ({parametros})', list(registro.values()))
        return id_
