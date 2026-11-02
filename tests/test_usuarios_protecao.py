import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import database as db
from services.usuarios import PERMISSOES, versao_usuario
from tests.forms import form_data


def novo(conn, **dados):
    return db.insert_usuario(conn, {'username': 'usuario.conferido', 'nome': 'Usuário conferido',
                                   'senha': 'AcessoSeguro@2026', **dados})


def test_duas_edicoes_simultaneas_nao_removem_ultimo_administrador(conn):
    aid = conn.execute("SELECT id FROM usuarios WHERE role='admin' AND ativo=1 LIMIT 1").fetchone()[0]
    outro = novo(conn, role='admin')
    conn.execute("UPDATE usuarios SET role='user' WHERE role='admin' AND id NOT IN (?,?)", (aid, outro))
    conn.commit()
    barrier = Barrier(2)
    def rebaixar(id_):
        c = db.get_conn()
        try:
            barrier.wait(timeout=10)
            try:
                db.update_usuario(c, id_, {'nome': 'Perfil alterado', 'role': 'user', 'ativo': '1'})
                return 'alterado'
            except db.ValidationError as error:
                assert 'último administrador' in str(error)
                return 'protegido'
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(rebaixar, (aid, outro))) == ['alterado', 'protegido']
    assert conn.execute("SELECT COUNT(*) FROM usuarios WHERE role='admin' AND ativo=1").fetchone()[0] == 1


@pytest.mark.parametrize('dados', [{'nome': ''}, {'nome': 'x'*201}, {'role': 'superadmin'},
                                  {'ativo': 'qualquer'}, {'perm_diario': 'qualquer'},
                                  {'funcionario_id': '9999999'}, {'funcionario_id': 'abc'}, {'senha': 'fraca'}])
def test_dados_invalidos_nao_alteram_usuario(conn, dados):
    id_ = novo(conn)
    antes = versao_usuario(conn, id_)
    with pytest.raises(db.ValidationError):
        db.update_usuario(conn, id_, dados)
    assert versao_usuario(conn, id_) == antes


def test_valor_zero_nao_concede_permissao(conn):
    id_ = novo(conn, perm_estoque='0', perm_diario='1')
    item = db.get_usuario_id(conn, id_)
    assert item['perm_estoque'] == 0 and item['perm_diario'] == 1
    db.update_usuario(conn, id_, {'nome': 'Atualizado', 'perm_diario': '0'})
    assert all(db.get_usuario_id(conn, id_)[p] == 0 for p in PERMISSOES)


def test_sessao_e_cadastro_desfeitos_se_auditoria_falhar(conn):
    id_ = novo(conn)
    token = db.create_user_session(conn, id_, '127.0.0.1', 'Teste')
    antes = versao_usuario(conn, id_)
    conn.execute("CREATE TEMP TRIGGER falha_auditoria_usuario BEFORE INSERT ON access_log BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.update_usuario(conn, id_, {'nome': 'Nome não confirmado', 'senha': 'OutraSenhaSegura@2026'})
    assert versao_usuario(conn, id_) == antes
    assert conn.execute('SELECT 1 FROM user_sessions WHERE session_token=?', (token,)).fetchone()


def test_sessao_propria_preservada_e_demais_revogadas(conn):
    id_ = novo(conn)
    primeira = db.create_user_session(conn, id_, '127.0.0.1', 'Primeira')
    segunda = db.create_user_session(conn, id_, '127.0.0.1', 'Segunda')
    db.update_usuario(conn, id_, {'nome': 'Nome confirmado'}, manter_sessao=primeira)
    assert conn.execute('SELECT 1 FROM user_sessions WHERE session_token=?', (primeira,)).fetchone()
    assert not conn.execute('SELECT 1 FROM user_sessions WHERE session_token=?', (segunda,)).fetchone()


def test_login_nao_invalida_edicao_mas_mudanca_de_acesso_sim(conn):
    id_ = novo(conn)
    versao = versao_usuario(conn, id_)
    db.update_last_login(conn, id_)
    assert versao_usuario(conn, id_) == versao
    db.update_usuario(conn, id_, {'nome': 'Mudança mais recente', 'perm_diario': '1'}, versao=versao)
    with pytest.raises(db.ValidationError, match='mudou'):
        db.update_usuario(conn, id_, {'nome': 'Edição antiga'}, versao=versao)
    assert db.get_usuario_id(conn, id_)['nome'] == 'Mudança mais recente'


def test_criacao_reenviada_nao_duplica_e_nao_registra_segredos(conn):
    senha = 'AcessoSeguro@2026'
    dados = {'nome': 'Reenvio', 'username': 'reenvio', 'senha': senha}
    id_ = db.insert_usuario(conn, dados, chave='cadastro-unico', quem='Administrador')
    assert db.insert_usuario(conn, dados, chave='cadastro-unico', quem='Administrador') == id_
    row = conn.execute('SELECT senha_hash,salt FROM usuarios WHERE id=?', (id_,)).fetchone()
    for log in conn.execute('SELECT acao FROM access_log'):
        assert senha not in log[0] and row['senha_hash'] not in log[0] and row['salt'] not in log[0]
    assert conn.execute("SELECT COUNT(*) FROM usuarios WHERE username='reenvio'").fetchone()[0] == 1


def test_formulario_preserva_opcoes_sem_reexibir_senha(client):
    form = form_data(client, '/setup/usuarios/novo', {'nome': 'Nome digitado', 'username': 'nome invalido',
                     'role': 'user', 'ativo': '0', 'acesso_diario.operar': '1', 'senha': 'AcessoSeguro@2026'})
    resposta = client.post('/setup/usuarios/novo', data=form)
    html = resposta.get_data(as_text=True)
    assert resposta.status_code == 200
    assert 'Nome digitado' in html and 'nome invalido' in html
    assert 'AcessoSeguro@2026' not in html
    from html.parser import HTMLParser
    class Campos(HTMLParser):
        def __init__(self):
            super().__init__()
            self.inputs, self.selecionados, self.select = {}, {}, None
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'input' and attrs.get('name'):
                self.inputs[attrs['name']] = attrs
            if tag == 'select':
                self.select = attrs.get('name')
            if tag == 'option' and 'selected' in attrs:
                self.selecionados[self.select] = attrs['value']
        def handle_endtag(self, tag):
            if tag == 'select':
                self.select = None
    campos = Campos()
    campos.feed(html)
    assert campos.selecionados['ativo'] == '0'
    assert 'checked' in campos.inputs['acesso_diario.operar']
    assert 'checked' not in campos.inputs['acesso_estoque.operar']
    assert 'readonly' not in campos.inputs['username']
    form['username'] = 'nome.valido'
    assert client.post('/setup/usuarios/novo', data=form).status_code == 302
    assert client.post('/setup/usuarios/novo', data=form).status_code == 302


def test_edicao_antiga_preserva_preenchimento_e_recusa_alteracao(client):
    conn = db.get_conn()
    try:
        id_ = novo(conn)
        url = f'/setup/usuarios/editar/{id_}'
        form = form_data(client, url, {'nome': 'Rascunho antigo', 'role': 'user', 'ativo': '1', 'perm_estoque': '1'})
        db.update_usuario(conn, id_, {'nome': 'Mudança recente', 'perm_diario': '1'})
        resposta = client.post(url, data=form)
        assert resposta.status_code == 200 and 'Rascunho antigo' in resposta.get_data(as_text=True)
        assert db.get_usuario_id(conn, id_)['nome'] == 'Mudança recente'
        assert db.get_usuario_id(conn, id_)['perm_diario'] == 1
    finally:
        conn.close()


def test_aprovacao_simultanea_cria_uma_conta_sem_permissoes(conn):
    db.insert_usuario_pendente(conn, 'Acesso solicitado', 'solicitacao', 'AcessoSeguro@2026')
    pid = conn.execute("SELECT id FROM usuarios_pendentes WHERE username='solicitacao'").fetchone()[0]
    barrier = Barrier(2)
    def aprovar():
        c = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.aprovar_usuario_pendente(c, pid)
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: aprovar(), range(2))) == [False, True]
    rows = conn.execute("SELECT * FROM usuarios WHERE username='solicitacao'").fetchall()
    assert len(rows) == 1 and rows[0]['role'] == 'user'
    assert all(rows[0][p] == 0 for p in PERMISSOES)


def test_aprovacao_com_falha_preserva_solicitacao_e_nao_cria_conta(conn):
    db.insert_usuario_pendente(conn, 'Acesso solicitado', 'solicitacao', 'AcessoSeguro@2026')
    pid = conn.execute("SELECT id FROM usuarios_pendentes WHERE username='solicitacao'").fetchone()[0]
    conn.execute("CREATE TEMP TRIGGER falha_solicitacao BEFORE DELETE ON usuarios_pendentes BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    with pytest.raises(sqlite3.IntegrityError):
        db.aprovar_usuario_pendente(conn, pid)
    assert conn.execute('SELECT 1 FROM usuarios_pendentes WHERE id=?', (pid,)).fetchone()
    assert not conn.execute("SELECT 1 FROM usuarios WHERE username='solicitacao'").fetchone()


def test_conflito_de_nome_preserva_solicitacao(conn):
    db.insert_usuario_pendente(conn, 'Acesso solicitado', 'solicitacao', 'AcessoSeguro@2026')
    pid = conn.execute("SELECT id FROM usuarios_pendentes WHERE username='solicitacao'").fetchone()[0]
    novo(conn, username='solicitacao')
    assert not db.aprovar_usuario_pendente(conn, pid)
    assert conn.execute('SELECT 1 FROM usuarios_pendentes WHERE id=?', (pid,)).fetchone()


def test_solicitacoes_simultaneas_nao_duplicam_nem_falham(conn):
    barrier = Barrier(2)
    def solicitar():
        c = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return db.insert_usuario_pendente(c, 'Solicitante fictício', 'simultaneo', 'AcessoSeguro@2026')
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: solicitar(), range(2)))
    assert sorted(r[0] for r in resultados) == [False, True]
    assert conn.execute("SELECT COUNT(*) FROM usuarios_pendentes WHERE username='simultaneo'").fetchone()[0] == 1
