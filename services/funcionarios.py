"""Cadastro de funcionários: validação e proteção contra gravações acidentais."""
import re
import json
from brasil import data_iso, agora_br
from exceptions import ValidationError, CampoObrigatorioError
from .transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao

STATUS = ('Ativo','Inativo','Férias','Afastado')
CAMPOS = {'nome':200,'funcao':200,'telefone':50,'email':254,'observacoes':3000}


def ensure_schema(conn, add_column):
    add_column(conn,'funcionarios','versao','INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS funcionarios_incrementar_versao
        AFTER UPDATE ON funcionarios WHEN NEW.versao=OLD.versao
        BEGIN UPDATE funcionarios SET versao=OLD.versao+1 WHERE id=NEW.id; END''')
    conn.execute('''CREATE TABLE IF NOT EXISTS funcionario_recuperacoes (
        id INTEGER PRIMARY KEY, funcionario_id INTEGER NOT NULL, usuario TEXT NOT NULL,
        motivo TEXT NOT NULL, criado_em TEXT NOT NULL, excluido_em_anterior TEXT NOT NULL,
        reter_ate_anterior TEXT, versao_anterior INTEGER NOT NULL)''')
    conn.execute("""CREATE TABLE IF NOT EXISTS funcionario_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, funcionario_id INTEGER NOT NULL,
        acao TEXT NOT NULL, usuario TEXT NOT NULL, criado_em TEXT NOT NULL,
        antes_json TEXT, depois_json TEXT, motivo TEXT NOT NULL DEFAULT '')""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_funcionario_eventos_funcionario ON funcionario_eventos(funcionario_id,id)')


def registrar_evento(conn, id_, acao, quem, antes, depois, motivo=''):
    def snapshot(valor):
        return json.dumps(dict(valor), ensure_ascii=False) if valor is not None else None
    conn.execute("""INSERT INTO funcionario_eventos
        (funcionario_id,acao,usuario,criado_em,antes_json,depois_json,motivo)
        VALUES (?,?,?,?,?,?,?)""", (id_,acao,quem or 'Não informado',agora_br().isoformat(timespec='seconds'),
                              snapshot(antes),snapshot(depois),motivo))


def consultar_eventos(conn, antes=None):
    valor = str(antes or '').strip()
    if valor and (not valor.isascii() or not valor.isdecimal() or len(valor)>19 or not 0<int(valor)<=9223372036854775807):
        raise ValidationError('Filtro de histórico inválido. Reabra a consulta.')
    rows = conn.execute('SELECT * FROM funcionario_eventos'
        + (' WHERE id<?' if valor else '') + ' ORDER BY id DESC LIMIT 51',
        (int(valor),) if valor else ()).fetchall()
    itens = []
    for row in rows[:50]:
        item = dict(row)
        item['antes'] = json.loads(item['antes_json']) if item['antes_json'] else {}
        item['depois'] = json.loads(item['depois_json']) if item['depois_json'] else {}
        itens.append(item)
    return itens, len(rows)>50


def normalizar(dados):
    resultado = {}
    for campo,limite in CAMPOS.items():
        valor = str(dados.get(campo) or '').strip()
        if len(valor)>limite:
            raise ValidationError(f'{campo.capitalize()}: use até {limite} caracteres.')
        resultado[campo] = valor
    if not resultado['nome']:
        raise CampoObrigatorioError('nome')
    if resultado['email'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',resultado['email']):
        raise ValidationError('Informe um e-mail válido ou deixe o campo vazio.')
    resultado['status'] = dados.get('status','Ativo')
    if resultado['status'] not in STATUS:
        raise ValidationError('Selecione uma situação válida para o funcionário.')
    try:
        resultado['data_admissao'] = data_iso(dados.get('data_admissao'),campo='Data de admissão')
    except ValueError as error:
        raise ValidationError(str(error)) from None
    return resultado


def criar(conn, dados, *, chave=None, quem=''):
    novos = normalizar(dados)
    payload = ['criar_funcionario',novos,quem]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['id']
        id_ = conn.execute(f"INSERT INTO funcionarios ({','.join(novos)}) VALUES ({','.join('?' for _ in novos)})",
                           list(novos.values())).lastrowid
        registrar_evento(conn,id_,'Cadastro',quem,None,conn.execute('SELECT * FROM funcionarios WHERE id=?',(id_,)).fetchone())
        confirmar_operacao(conn,chave,payload,{'id':id_})
        return id_


def editar(conn, id_, dados, *, versao=None, quem=''):
    with transacao(conn):
        atual = conn.execute('SELECT * FROM funcionarios WHERE id=? AND excluido_em IS NULL',(id_,)).fetchone()
        if not atual:
            raise ValidationError('Funcionário não encontrado. Atualize a lista.')
        conferir_versao(atual['versao'],versao)
        novos = normalizar({**dict(atual),**dados})
        conn.execute(f"UPDATE funcionarios SET {','.join(c+'=?' for c in novos)} WHERE id=?",
                     [*novos.values(),id_])
        registrar_evento(conn,id_,'Edição',quem,atual,conn.execute('SELECT * FROM funcionarios WHERE id=?',(id_,)).fetchone())


def excluir(conn, id_, quem='', *, versao=None, chave=None):
    import database as db
    payload = ['excluir_funcionario',id_,quem,versao]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior
        atual = db.get_funcionario(conn,id_)
        if not atual:
            raise ValidationError('Funcionário não encontrado. Atualize a lista.')
        conferir_versao(atual['versao'],versao)
        vinculos = [('ferramentas','responsavel_id','ferramentas sob sua responsabilidade'),
                    ('movimentacoes','responsavel_id','histórico de movimentações'),
                    ('kit_retiradas','responsavel_id','retiradas de kits'),
                    ('pedidos','funcionario_id','pedidos vinculados'),
                    ('usuarios','funcionario_id','conta de acesso vinculada'),
                    ('equipe_membros','funcionario_id','participação em equipe'),
                    ('equipes','encarregado_id','responsabilidade por equipe'),
                    ('diario_efetivo','funcionario_id','participação em diários')]
        for tabela,campo,descricao in vinculos:
            if conn.execute(f'SELECT 1 FROM {tabela} WHERE {campo}=? LIMIT 1',(id_,)).fetchone():
                raise ValidationError(f'Este funcionário possui {descricao}. Preserve o cadastro; revise os vínculos ou altere sua situação para inativo.')
        for row in conn.execute("SELECT snapshot_json FROM lixeira WHERE tipo IN ('diario','equipe','ferramenta')"):
            try:
                snapshot = json.loads(row['snapshot_json'])
            except (ValueError,TypeError):
                raise ValidationError('Há arquivo inválido na lixeira. Confira os históricos antes de excluir funcionários.') from None
            if not isinstance(snapshot,dict) or not isinstance(snapshot.get('pai'),dict) or not isinstance(snapshot.get('filhos',{}),dict):
                raise ValidationError('Há arquivo inválido na lixeira. Confira os históricos antes de excluir funcionários.')
            pai,filhos = snapshot.get('pai',{}),snapshot.get('filhos',{})
            ligado = pai.get('encarregado_id') == id_ or pai.get('responsavel_id') == id_
            for tabela,campo in [('diario_efetivo','funcionario_id'),('equipe_membros','funcionario_id'),('movimentacoes','responsavel_id')]:
                registros = filhos.get(tabela,[])
                if not isinstance(registros,list) or any(not isinstance(r,dict) for r in registros):
                    raise ValidationError('Há arquivo inválido na lixeira. Confira os históricos antes de excluir funcionários.')
                ligado = ligado or any(r.get(campo)==id_ for r in registros)
            if ligado:
                raise ValidationError('Funcionário vinculado a um registro na lixeira. Preserve o cadastro para permitir a restauração.')
        db._delete_funcionario(conn,id_,quem)
        registrar_evento(conn,id_,'Exclusão',quem,atual,conn.execute('SELECT * FROM funcionarios WHERE id=?',(id_,)).fetchone())
        resultado = {'modo':'retido' if conn.execute('SELECT 1 FROM funcionarios WHERE id=?',(id_,)).fetchone() else 'lixeira'}
        confirmar_operacao(conn,chave,payload,resultado)
        return resultado


def restaurar_arquivo(conn, snapshot, quem=''):
    import database as db
    with transacao(conn,commit=False):
        if snapshot.get('_tabela') != 'funcionarios' or not isinstance(snapshot.get('pai'),dict):
            raise ValidationError('Arquivo de funcionário inválido.')
        pai = dict(snapshot['pai'])
        id_ = pai.get('id')
        if type(id_) is not int or not 0<id_<=9223372036854775807:
            raise ValidationError('Arquivo sem identificação válida do funcionário.')
        if conn.execute('SELECT 1 FROM funcionarios WHERE id=?',(id_,)).fetchone():
            raise ValidationError('Já existe um funcionário com a identificação original. Nenhum cadastro foi substituído.')
        pai['versao'] = int(pai.get('versao',0))+1
        campos = ','.join(db._safe_ident(c) for c in pai)
        conn.execute(f"INSERT INTO funcionarios ({campos}) VALUES ({','.join('?' for _ in pai)})",list(pai.values()))
        registrar_evento(conn,id_,'Restauração da lixeira',quem,None,pai)
        return id_


def recuperar_desligado(conn, id_, motivo, quem='', *, versao=None, chave=None):
    motivo = str(motivo or '').strip()
    if not motivo or len(motivo)>1000:
        raise ValidationError('Informe o motivo da recuperação com até 1.000 caracteres.')
    payload = ['recuperar_funcionario_desligado',id_,motivo,quem,versao]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['id']
        atual = conn.execute('''SELECT * FROM funcionarios WHERE id=? AND excluido_em IS NOT NULL
            AND date(reter_ate)>=hoje_br()''',(id_,)).fetchone()
        if not atual:
            raise ValidationError('Cadastro desligado não disponível para recuperação. Atualize a lista.')
        conferir_versao(atual['versao'],versao)
        conn.execute("UPDATE funcionarios SET status='Inativo',excluido_em=NULL,reter_ate=NULL WHERE id=?",(id_,))
        conn.execute('''INSERT INTO funcionario_recuperacoes
            (funcionario_id,usuario,motivo,criado_em,excluido_em_anterior,reter_ate_anterior,versao_anterior)
            VALUES (?,?,?,?,?,?,?)''',(id_,quem,motivo,agora_br().isoformat(timespec='seconds'),
                                      atual['excluido_em'],atual['reter_ate'],atual['versao']))
        registrar_evento(conn,id_,'Recuperação',quem,atual,conn.execute('SELECT * FROM funcionarios WHERE id=?',(id_,)).fetchone(),motivo)
        confirmar_operacao(conn,chave,payload,{'id':id_})
        return id_


def consultar_recuperacoes(conn, antes=None):
    valor = str(antes or '').strip()
    if valor and (not valor.isascii() or not valor.isdecimal() or len(valor)>19 or not 0<int(valor)<=9223372036854775807):
        raise ValidationError('Filtro de histórico inválido. Reabra a consulta.')
    rows = conn.execute('''SELECT r.*,f.nome AS nome_atual FROM funcionario_recuperacoes r
        LEFT JOIN funcionarios f ON f.id=r.funcionario_id'''
        + (' WHERE r.id<?' if valor else '')+' ORDER BY r.id DESC LIMIT 51',
        (int(valor),) if valor else ()).fetchall()
    return rows[:50],len(rows)>50
