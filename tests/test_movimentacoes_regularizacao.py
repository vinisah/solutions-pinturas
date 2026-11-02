import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import database as db
from services.regularizacao_movimentacoes import conferencia, regularizar
from tests.test_movimentacoes_devolucao import saida
from tests.forms import form_data
from services.estatisticas import movimentacoes_mensais


def preparar(conn, status=None, documento=True):
    fid, mid = saida(conn)
    conn.execute('UPDATE movimentacoes SET status=?,data=? WHERE id=?', (status, '2026-01-10', mid))
    conn.commit()
    if documento:
        db.create_documento_retirada(conn, [mid], 'Emissor anterior')
    return fid, mid


def dados(**outros):
    return {'situacao': 'Concluída', 'data_devolucao': '03/02/2026',
            'local_confirmado': 'Depósito conferido', 'confirmado': '1',
            'justificativa': 'Conferência física e consulta ao comprovante antigo', **outros}


def confirmar(conn, mid, form=None, **opcoes):
    return regularizar(conn, mid, form or dados(), quem='Conferente',
                       versao=conferencia(conn, mid)['versao'], **opcoes)


@pytest.mark.parametrize('status', [None, '', 'Legado'])
def test_devolucao_real_preserva_antes_e_revisa_documento(conn, status):
    fid, mid = preparar(conn, status)
    antes = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone())
    retornos_antes = movimentacoes_mensais(conn, 2026)[0][1]['retornos']
    resultado = confirmar(conn, mid)
    mov = dict(conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone())
    assert mov['status'] == 'Concluída' and mov['devolvido_em'] == '2026-02-03'
    assert mov['devolvido_por'] == ''
    ferramenta = db.get_ferramenta(conn, fid)
    assert ferramenta['status'] == 'Disponível' and ferramenta['local'] == 'Depósito conferido'
    assert resultado['ferramenta_atualizada']
    evento = conn.execute("SELECT * FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Regularização'", (mid,)).fetchone()
    assert json.loads(evento['antes_json']) == antes
    assert json.loads(evento['depois_json'])['conferencia']['ferramenta_antes']['status'] == 'Em Uso'
    documento = db.get_documento_retirada(conn, mid)
    assert documento['versao'] == 2 and documento['situacao'] == 'Vigente'
    assert conn.execute('SELECT COUNT(*) FROM documento_retirada_revisoes WHERE documento_id=?', (documento['id'],)).fetchone()[0] == 2
    serie, _ = movimentacoes_mensais(conn, 2026)
    assert serie[1]['retornos'] == retornos_antes + 1


def test_data_desconhecida_nao_e_inventada(conn):
    fid, mid = preparar(conn)
    confirmar(conn, mid, dados(data_devolucao='', sem_data='1'))
    mov = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()
    assert mov['status'] == 'Concluída' and mov['devolvido_em'] is None
    evento = conn.execute("SELECT depois_json FROM movimentacao_eventos WHERE movimentacao_id=?", (mid,)).fetchone()
    assert json.loads(evento[0])['conferencia']['data_devolucao_desconhecida'] is True


@pytest.mark.parametrize('alteracao', [
    {'situacao': 'Outro'}, {'confirmado': ''}, {'justificativa': ''},
    {'justificativa': 'x' * 1001}, {'data_devolucao': ''}, {'data_devolucao': '31/02/2026'},
    {'data_devolucao': '01/01/2026'}, {'data_devolucao': '01/01/9999'},
    {'sem_data': '1'}, {'local_confirmado': ''}, {'local_confirmado': 'x' * 201},
    {'situacao': 'Corrigida'},
])
def test_preenchimento_invalido_nao_altera_registros(conn, alteracao):
    fid, mid = preparar(conn)
    antes = conferencia(conn, mid)
    with pytest.raises(db.ValidationError):
        confirmar(conn, mid, dados(**alteracao))
    assert conferencia(conn, mid) == antes
    assert not conn.execute("SELECT 1 FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Regularização'", (mid,)).fetchone()


def test_saida_por_engano_nao_gera_devolucao_e_anula_comprovante(conn):
    fid, mid = preparar(conn)
    confirmar(conn, mid, dados(situacao='Corrigida', data_devolucao=''))
    mov = conn.execute('SELECT * FROM movimentacoes WHERE id=?', (mid,)).fetchone()
    assert mov['status'] == 'Corrigida' and mov['devolvido_em'] is None and mov['devolvido_por'] == ''
    assert db.get_documento_retirada(conn, mid)['situacao'] == 'Anulado'


def test_confirmar_ativa_exige_responsavel_e_local_e_permite_devolucao_normal(conn):
    fid, mid = preparar(conn)
    responsavel = db.insert_funcionario(conn, {'nome': 'Responsável conferido'})
    form = dados(situacao='Ativa', data_devolucao='', responsavel_id=str(responsavel), local_confirmado='Obra conferida')
    confirmar(conn, mid, form)
    ferramenta = db.get_ferramenta(conn, fid)
    assert ferramenta['status'] == 'Em Uso' and ferramenta['local'] == 'Obra conferida'
    assert ferramenta['responsavel_id'] == responsavel
    assert db.get_documento_retirada(conn, mid)['destino'] == 'Obra conferida'
    assert db.concluir_movimentacao(conn, mid, quem='Recebedor')


@pytest.mark.parametrize('status', ['Ativa', None, 'Legado'])
def test_outra_retirada_impede_liberar_ferramenta(conn, status):
    fid, mid = preparar(conn)
    outro = conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,data,destino,origem) VALUES (?,?,'2026-03-01','Outra obra','Depósito')", (fid, status)).lastrowid
    conn.commit()
    antes = db.get_ferramenta(conn, fid)
    resultado = confirmar(conn, mid, dados(local_confirmado=''))
    assert not resultado['ferramenta_atualizada']
    assert db.get_ferramenta(conn, fid) == antes
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (outro,)).fetchone()[0] == status


def test_manutencao_nao_e_encerrada_pela_regularizacao(conn):
    fid, mid = preparar(conn)
    conn.execute("UPDATE ferramentas SET status='Manutenção' WHERE id=?", (fid,))
    conn.execute("INSERT INTO manutencoes(ferramenta_id,status,data_entrada) VALUES (?,'Em Manutenção','2026-03-01')", (fid,))
    conn.commit()
    antes = db.get_ferramenta(conn, fid)
    confirmar(conn, mid, dados(local_confirmado=''))
    assert db.get_ferramenta(conn, fid) == antes
    assert conn.execute("SELECT 1 FROM manutencoes WHERE ferramenta_id=? AND status='Em Manutenção'", (fid,)).fetchone()


@pytest.mark.parametrize('alterar', ['ferramenta', 'outra_movimentacao', 'documento'])
def test_conferencia_desatualizada_nao_sobrescreve(conn, alterar):
    fid, mid = preparar(conn)
    versao = conferencia(conn, mid)['versao']
    if alterar == 'ferramenta':
        conn.execute("UPDATE ferramentas SET local='Outro local' WHERE id=?", (fid,))
    elif alterar == 'outra_movimentacao':
        conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,origem,destino,data) VALUES (?,'Ativa','Depósito','Obra','2026-03-01')", (fid,))
    else:
        documento = db.get_documento_retirada(conn, mid)
        conn.execute('UPDATE documentos_retirada SET versao=versao+1 WHERE id=?', (documento['id'],))
    conn.commit()
    with pytest.raises(db.ValidationError, match='mudaram'):
        regularizar(conn, mid, dados(), quem='Conferente', versao=versao)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] is None


@pytest.mark.parametrize('tabela', ['movimentacao_eventos', 'documento_retirada_revisoes', 'operacoes_confirmadas'])
def test_falha_no_historico_documento_ou_recibo_desfaz_tudo(conn, tabela):
    fid, mid = preparar(conn)
    antes = conferencia(conn, mid)
    conn.execute(f"CREATE TEMP TRIGGER falha_regularizacao BEFORE INSERT ON {tabela} BEGIN SELECT RAISE(ABORT,'falha simulada'); END")
    with pytest.raises(sqlite3.IntegrityError):
        confirmar(conn, mid, chave='regularizar-falha')
    assert conferencia(conn, mid) == antes


def test_reenvios_simultaneos_geram_um_evento(conn):
    fid, mid = preparar(conn)
    versao = conferencia(conn, mid)['versao']
    barrier = Barrier(2)
    def enviar():
        c = db.get_conn()
        try:
            barrier.wait(timeout=10)
            return regularizar(c, mid, dados(), quem='Conferente', versao=versao, chave='regularizar-unico')
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(lambda _: enviar(), range(2)))
    assert resultados[0] == resultados[1]
    assert conn.execute("SELECT COUNT(*) FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Regularização'", (mid,)).fetchone()[0] == 1
    # Reenvio antigo após nova retirada não libera a ferramenta novamente.
    db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Nova obra'})
    assert regularizar(conn, mid, dados(), quem='Conferente', versao=versao, chave='regularizar-unico') == resultados[0]
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'


def test_formulario_preservado_historico_e_reenvio(client):
    conn = db.get_conn()
    try:
        fid, mid = preparar(conn)
        url = f'/movimentacoes/regularizar/{mid}'
        assert url in client.get('/movimentacoes?status=A+conferir').get_data(as_text=True)
        form = form_data(client, url, dados(justificativa=''))
        resposta = client.post(url, data=form)
        html = resposta.get_data(as_text=True)
        assert resposta.status_code == 200 and 'Explique a conferência' in html
        assert 'Depósito conferido' in html and '03/02/2026' in html
        form['justificativa'] = 'Conferência feita pelo administrador'
        for _ in range(2):
            resposta = client.post(url, data=form)
            assert resposta.status_code == 302 and '/movimentacoes/historico' in resposta.location
        html = client.get(resposta.location).get_data(as_text=True)
        assert 'Regularização' in html and '03/02/2026' in html
        assert 'Conferência feita pelo administrador' in html
        assert client.get(url).status_code == 302
    finally:
        conn.close()


def test_usuario_comum_nao_regulariza(client_user):
    client, csrf, _ = client_user
    conn = db.get_conn()
    try:
        fid, mid = preparar(conn)
        conn.execute("UPDATE usuarios SET perm_movimentacoes=1 WHERE username='comum'")
        conn.commit()
        url = f'/movimentacoes/regularizar/{mid}'
        assert client.get(url).status_code == 302
        assert client.post(url, data=dados(csrf_token=csrf)).status_code == 302
        assert url not in client.get('/movimentacoes?status=A+conferir').get_data(as_text=True)
        assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] is None
    finally:
        conn.close()


@pytest.mark.parametrize('motivo', ['sem_responsavel', 'responsavel_inativo', 'manutencao', 'outra_retirada', 'sem_ferramenta'])
def test_retirada_ativa_nao_aceita_vinculos_invalidos(conn, motivo):
    fid, mid = preparar(conn)
    rid = db.insert_funcionario(conn, {'nome': 'Responsável do teste'})
    if motivo == 'responsavel_inativo':
        conn.execute("UPDATE funcionarios SET status='Inativo' WHERE id=?", (rid,))
    elif motivo == 'manutencao':
        conn.execute("UPDATE ferramentas SET status='Manutenção' WHERE id=?", (fid,))
    elif motivo == 'outra_retirada':
        conn.execute("INSERT INTO movimentacoes(ferramenta_id,status,origem,destino,data) VALUES (?,'Ativa','Depósito','Obra','2026-03-01')", (fid,))
    elif motivo == 'sem_ferramenta':
        conn.execute('DELETE FROM ferramentas WHERE id=?', (fid,))
    conn.commit()
    antes = conferencia(conn, mid)
    form = dados(situacao='Ativa', data_devolucao='', responsavel_id='' if motivo == 'sem_responsavel' else str(rid))
    with pytest.raises(db.ValidationError):
        confirmar(conn, mid, form)
    assert conferencia(conn, mid) == antes


def test_situacao_ja_definida_nao_e_reescrita(conn):
    fid, mid = preparar(conn, 'Ativa')
    with pytest.raises(db.ValidationError, match='situação definida'):
        confirmar(conn, mid)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == 'Ativa'


def test_comprovante_anulado_por_erro_legado_volta_a_vigente_com_revisao(conn):
    fid, mid = preparar(conn)
    doc = db.get_documento_retirada(conn, mid)
    conn.execute("UPDATE documentos_retirada SET situacao='Anulado' WHERE id=?", (doc['id'],))
    conn.commit()
    confirmar(conn, mid)
    assert db.get_documento_retirada(conn, mid)['situacao'] == 'Vigente'
    anterior = conn.execute('SELECT snapshot_json FROM documento_retirada_revisoes WHERE documento_id=? AND versao=1', (doc['id'],)).fetchone()[0]
    assert json.loads(anterior)['situacao'] == 'Anulado'


def test_regularizacao_de_ferramenta_arquivada_preserva_arquivo_e_permite_restaurar(conn):
    fid, mid = preparar(conn)
    # Simula arquivo legado produzido antes do bloqueio de exclusão incerta.
    conn.execute("UPDATE ferramentas SET status='Disponível' WHERE id=?", (fid,))
    snap = db._snapshot(conn, 'ferramentas', 'id=?', (fid,), children=[('movimentacoes', 'ferramenta_id')])
    db.arquivar(conn, 'ferramenta', fid, 'Arquivo legado fictício', snap, 'Autor anterior')
    conn.execute('DELETE FROM ferramentas WHERE id=?', (fid,))
    conn.commit()
    arquivo = conn.execute("SELECT * FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()
    with pytest.raises(db.ValidationError):
        db.restaurar_lixeira(conn, arquivo['id'])
    confirmar(conn, mid, dados(local_confirmado=''))
    assert conn.execute('SELECT snapshot_json FROM lixeira WHERE id=?', (arquivo['id'],)).fetchone()[0] == arquivo['snapshot_json']
    assert db.restaurar_lixeira(conn, arquivo['id']) == ('ferramenta', fid)
    assert db.get_ferramenta(conn, fid)
    assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == 'Concluída'


def test_formulario_sem_token_ou_versao_nao_confirma(client):
    conn = db.get_conn()
    try:
        fid, mid = preparar(conn)
        url = f'/movimentacoes/regularizar/{mid}'
        for campo in ('versao', 'operacao_token'):
            form = form_data(client, url, dados())
            form.pop(campo)
            resposta = client.post(url, data=form)
            assert resposta.status_code == 200
            assert conn.execute('SELECT status FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] is None
    finally:
        conn.close()


def test_recebedor_confirmado_e_distinto_do_autor_da_conferencia(conn):
    fid, mid = preparar(conn)
    confirmar(conn, mid, dados(recebido_por='Recebedor identificado no comprovante'))
    assert conn.execute('SELECT devolvido_por FROM movimentacoes WHERE id=?', (mid,)).fetchone()[0] == 'Recebedor identificado no comprovante'
    assert conn.execute("SELECT usuario FROM movimentacao_eventos WHERE movimentacao_id=? AND acao='Regularização'", (mid,)).fetchone()[0] == 'Conferente'


def test_identificador_fora_do_limite_nao_produz_erro_interno(client):
    resposta = client.get('/movimentacoes/regularizar/9999999999999999999999999999999999')
    assert resposta.status_code == 302
    assert 'status=A+conferir' in resposta.location


def test_regularizacao_historica_sem_cadastro_exibe_limite_correto(client):
    conn = db.get_conn()
    try:
        fid, mid = preparar(conn)
        conn.execute('DELETE FROM ferramentas WHERE id=?', (fid,))
        conn.commit()
        url = f'/movimentacoes/regularizar/{mid}'
        form = form_data(client, url, dados(local_confirmado=''))
        resposta = client.post(url, data=form, follow_redirects=True)
        assert resposta.status_code == 200
        html = resposta.get_data(as_text=True)
        assert 'foi regularizado somente seu registro histórico' in html
        assert 'Situação não informada' in html and 'Ferramenta sem cadastro atual' in html
        assert 'Recebido por: Não informado' in html
    finally:
        conn.close()
