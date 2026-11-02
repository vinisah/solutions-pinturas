"""Setores de obra: cadastro validado e exclusão com vínculos preservados."""
import json
from brasil import agora_br
from exceptions import ValidationError
from constants import DIARIO_SETOR_STATUS
from .transacoes import transacao, resultado_anterior, confirmar_operacao, conferir_versao


def ensure_schema(conn, add_column):
    add_column(conn,'obra_setores','versao','INTEGER NOT NULL DEFAULT 0')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS setores_incrementar_versao
        AFTER UPDATE ON obra_setores WHEN NEW.versao=OLD.versao
        BEGIN UPDATE obra_setores SET versao=OLD.versao+1 WHERE id=NEW.id; END''')


    conn.execute("""CREATE TABLE IF NOT EXISTS setor_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, setor_id INTEGER NOT NULL,
        obra_id INTEGER NOT NULL, obra_nome TEXT, acao TEXT NOT NULL,
        usuario TEXT NOT NULL, criado_em TEXT NOT NULL, dados_json TEXT NOT NULL)""")


def registrar_evento(conn, setor, acao, quem):
    dados = dict(setor)
    obra = conn.execute('SELECT nome FROM obras WHERE id=?',(dados['obra_id'],)).fetchone()
    conn.execute("""INSERT INTO setor_eventos
        (setor_id,obra_id,obra_nome,acao,usuario,criado_em,dados_json) VALUES (?,?,?,?,?,?,?)""",
        (dados['id'],dados['obra_id'],obra['nome'] if obra else None,acao,quem or 'Não informado',
         agora_br().isoformat(timespec='seconds'),json.dumps(dados,ensure_ascii=False)))


def consultar_eventos(conn, antes=None):
    valor = str(antes or '').strip()
    if valor and (not valor.isascii() or not valor.isdecimal() or len(valor)>19 or not 0<int(valor)<=9223372036854775807):
        raise ValidationError('Filtro de histórico inválido. Reabra a consulta.')
    rows = conn.execute('SELECT * FROM setor_eventos'+(' WHERE id<?' if valor else '')+
        ' ORDER BY id DESC LIMIT 51',(int(valor),) if valor else ()).fetchall()
    itens = []
    for row in rows[:50]:
        item = dict(row)
        item['dados'] = json.loads(item['dados_json'])
        itens.append(item)
    return itens,len(rows)>50


def criar(conn, obra_id, dados, chave=None, quem=''):

    nome = str(dados.get('nome') or '').strip()
    descricao = str(dados.get('descricao') or '').strip()
    status = dados.get('status','Liberado')
    if not nome or len(nome)>200:
        raise ValidationError('Informe o nome do setor com até 200 caracteres.')
    if len(descricao)>2000:
        raise ValidationError('Use até 2.000 caracteres na descrição do setor.')
    if status not in DIARIO_SETOR_STATUS:
        raise ValidationError('Selecione uma situação válida para o setor.')
    payload = ['criar_setor',obra_id,nome,descricao,status,quem]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['id']
        if not conn.execute('SELECT 1 FROM obras WHERE id=?',(obra_id,)).fetchone():
            raise ValidationError('Obra não encontrada. Atualize a lista.')
        if any(r['nome'].strip().casefold()==nome.casefold() for r in conn.execute('SELECT nome FROM obra_setores WHERE obra_id=?',(obra_id,))):
            raise ValidationError('Já existe um setor com esse nome nesta obra. Confira a lista antes de cadastrar.')
        id_ = conn.execute('INSERT INTO obra_setores(obra_id,nome,descricao,status) VALUES (?,?,?,?)',
                           (obra_id,nome,descricao,status)).lastrowid
        registrar_evento(conn,conn.execute('SELECT * FROM obra_setores WHERE id=?',(id_,)).fetchone(),'Cadastro',quem)
        confirmar_operacao(conn,chave,payload,{'id':id_})
        return id_


def excluir(conn, id_, quem='', *, versao=None, chave=None):
    import database as db
    payload = ['excluir_setor',id_,versao,quem]
    with transacao(conn):
        anterior = resultado_anterior(conn,chave,payload)
        if anterior is not None:
            return anterior['obra_id']
        setor = conn.execute('SELECT * FROM obra_setores WHERE id=?',(id_,)).fetchone()
        if not setor:
            raise ValidationError('Setor não encontrado. Atualize a lista.')
        conferir_versao(setor['versao'],versao)
        if conn.execute('SELECT 1 FROM diarios WHERE setor_id=? LIMIT 1',(id_,)).fetchone():
            raise ValidationError('Setor usado em diário. não pode ser excluído.')
        from services.vinculos_arquivados import possui_vinculo
        if possui_vinculo(conn,('diario',),'setor_id',id_):
            raise ValidationError('Setor usado em diário na lixeira. Preserve o cadastro para permitir a restauração.')
        obra = conn.execute('SELECT nome FROM obras WHERE id=?',(setor['obra_id'],)).fetchone()
        rotulo = setor['nome'] + ('. '+obra['nome'] if obra else '')
        db.arquivar(conn,'setor',id_,rotulo,db._snapshot(conn,'obra_setores','id=?',(id_,)),quem)
        conn.execute('DELETE FROM obra_setores WHERE id=?',(id_,))
        registrar_evento(conn,setor,'Exclusão',quem)
        confirmar_operacao(conn,chave,payload,{'obra_id':setor['obra_id']})
        return setor['obra_id']


def restaurar_arquivo(conn, snapshot, quem=''):
    import database as db
    with transacao(conn,commit=False):
        if snapshot.get('_tabela') != 'obra_setores' or not isinstance(snapshot.get('pai'),dict):
            raise ValidationError('Arquivo de setor inválido. Confira a restauração.')
        pai = dict(snapshot['pai'])
        for campo in ('id','obra_id'):
            if type(pai.get(campo)) is not int or not 0 < pai[campo] <= 9223372036854775807:
                raise ValidationError('Arquivo sem identificação válida do setor ou obra.')
        if not conn.execute('SELECT 1 FROM obras WHERE id=?',(pai['obra_id'],)).fetchone():
            raise ValidationError('A obra do setor não existe. Restaure primeiro a obra, se estiver na lixeira.')
        if conn.execute('SELECT 1 FROM obra_setores WHERE id=?',(pai['id'],)).fetchone():
            raise ValidationError('Já existe um setor com a identificação original. Nenhum cadastro foi substituído.')
        nome = str(pai.get('nome') or '').strip().casefold()
        if not nome:
            raise ValidationError('Arquivo de setor sem nome. Confira a restauração.')
        if any(r['nome'].strip().casefold()==nome for r in conn.execute(
                'SELECT nome FROM obra_setores WHERE obra_id=?',(pai['obra_id'],))):
            raise ValidationError('Já existe um setor com esse nome nesta obra. Confira os cadastros antes de restaurar.')
        pai['versao'] = int(pai.get('versao',0))+1
        campos = ','.join(db._safe_ident(c) for c in pai)
        parametros = ','.join('?' for _ in pai)
        conn.execute(f'INSERT INTO obra_setores ({campos}) VALUES ({parametros})',list(pai.values()))
        registrar_evento(conn,pai,'Restauração da lixeira',quem)
        return pai['id']
