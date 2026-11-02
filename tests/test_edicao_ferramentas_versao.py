import pytest
import database as db
from tests.forms import form_data


def preparar(conn):
    db.insert_categoria_ferramenta(conn, 'Edição concorrente')
    return db.insert_ferramenta(conn, {'tipo': 'Edição concorrente'})


@pytest.mark.parametrize('componente', [False, True])
def test_segundo_formulario_nao_sobrescreve_primeiro(client, componente):
    conn = db.get_conn()
    fid = preparar(conn)
    cid = db.insert_componente(conn, fid, {'nome': 'Mandril'}) if componente else None
    conn.close()
    url = f'/componentes/editar/{cid}' if componente else f'/ferramentas/editar/{fid}'
    primeiro = form_data(client, url, {'nome': 'Mandril novo', 'observacoes': 'Primeira edição'})
    segundo = form_data(client, url, {'nome': 'Mandril antigo', 'observacoes': 'Anotação preservada'})
    assert client.post(url, data=primeiro).status_code == 302
    response = client.post(url, data=segundo)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'alterado após a abertura' in html
    assert 'Anotação preservada' in html
    # Reenviar o mesmo formulário mantém o bloqueio, sem assumir aprovação do conflito.
    assert client.post(url, data=segundo).status_code == 200
    conn = db.get_conn()
    atual = db.get_componente(conn, cid) if componente else db.get_ferramenta(conn, fid)
    assert atual['observacoes'] == 'Primeira edição'
    conn.close()


def test_retirada_invalida_formulario_de_cadastro(conn):
    fid = preparar(conn)
    versao = db.get_ferramenta(conn, fid)['versao']
    db.insert_movimentacao(conn, {'ferramenta_id': fid, 'destino': 'Obra'})
    with pytest.raises(db.ValidationError, match='alterado após'):
        db.update_ferramenta(conn, fid, {'observacoes': 'Antigo'}, versao=versao)
    assert db.get_ferramenta(conn, fid)['status'] == 'Em Uso'


def test_restauracao_invalida_formulario_anterior_a_exclusao(conn):
    fid = preparar(conn)
    versao = db.get_ferramenta(conn, fid)['versao']
    db.delete_ferramenta(conn, fid)
    lid = conn.execute("SELECT id FROM lixeira WHERE tipo='ferramenta' AND ref_id=?", (fid,)).fetchone()[0]
    db.restaurar_lixeira(conn, lid)
    with pytest.raises(db.ValidationError, match='alterado após'):
        db.update_ferramenta(conn, fid, {'observacoes': 'Antigo'}, versao=versao)


def test_post_sem_versao_nao_altera_ferramenta(client, csrf_token):
    conn = db.get_conn()
    fid = preparar(conn)
    conn.close()
    response = client.post(f'/ferramentas/editar/{fid}', data={
        'csrf_token': csrf_token, 'observacoes': 'Sem conferir'})
    assert response.status_code == 200
    assert 'Reabra o cadastro' in response.get_data(as_text=True)
    conn = db.get_conn()
    assert db.get_ferramenta(conn, fid)['observacoes'] == ''
    conn.close()


@pytest.mark.parametrize('componente', [False, True])
def test_reenvio_do_cadastro_cria_apenas_um_registro(client, componente):
    conn = db.get_conn()
    fid = preparar(conn)
    tipo = db.get_ferramenta(conn, fid)['tipo']
    conn.close()
    url = f'/ferramentas/{fid}/componentes/novo' if componente else '/ferramentas/nova'
    dados = form_data(client, url, {'tipo': tipo, 'nome': 'Componente único', 'quantidade': '2'})
    assert client.post(url, data=dados).status_code == 302
    assert client.post(url, data=dados).status_code == 302
    conn = db.get_conn()
    if componente:
        assert len(db.get_componentes(conn, fid)) == 1
    else:
        assert conn.execute('SELECT COUNT(*) FROM ferramentas WHERE tipo=?', (tipo,)).fetchone()[0] == 2
        assert conn.execute('SELECT ultimo FROM ferramentas_sequencias WHERE tipo=?', (tipo,)).fetchone()[0] == 2
    conn.close()


def test_cadastro_sem_identificador_nao_cria_ferramenta(client, csrf_token):
    conn = db.get_conn()
    db.insert_categoria_ferramenta(conn, 'Sem identificador')
    conn.close()
    response = client.post('/ferramentas/nova', data={
        'csrf_token': csrf_token, 'tipo': 'Sem identificador'})
    assert response.status_code == 200
    assert 'Reabra o formulário' in response.get_data(as_text=True)
    conn = db.get_conn()
    assert not conn.execute("SELECT 1 FROM ferramentas WHERE tipo='Sem identificador'").fetchone()
    conn.close()
