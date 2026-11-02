import json
import pytest
import database as db
from services.analise_funcionarios import ocorrencias_devolucao, resumo_kits_por_responsavel


@pytest.mark.parametrize('raw', [None, '', '{ruim', '{}', 'null', '[]', '[1]', '[{}]',
    '[{"qtd_faltou": -1,"qtd_quebrou":0,"qtd_perdeu":0}]',
    '[{"qtd_faltou": true,"qtd_quebrou":0,"qtd_perdeu":0}]',
    '[{"qtd_faltou": "NaN","qtd_quebrou":0,"qtd_perdeu":0}]',
    '[{"qtd_faltou": "Infinity","qtd_quebrou":0,"qtd_perdeu":0}]'])
def test_dado_invalido_exige_conferencia(raw):
    assert ocorrencias_devolucao(raw) is None


def test_quantidades_br_e_zero_explicito():
    assert ocorrencias_devolucao(json.dumps([
        dict(qtd_faltou='1,5', qtd_quebrou=2, qtd_perdeu=0)])) == 3.5
    assert ocorrencias_devolucao(json.dumps([
        dict(qtd_faltou=0, qtd_quebrou=0, qtd_perdeu=0)])) == 0


def preparar(conn):
    fid = conn.execute("INSERT INTO funcionarios(nome,status) VALUES ('Pessoa de teste','Ativo')").lastrowid
    kid = conn.execute("INSERT INTO kits(nome,status) VALUES ('Kit de teste','Disponível')").lastrowid
    valido = json.dumps([dict(qtd_faltou='1,5', qtd_quebrou=0, qtd_perdeu=0)])
    for status, conteudo in [('Devolvido', valido), ('Devolvido', '{ruim'),
                             ('Aguardando Aprovação', valido), ('Em Campo', None), ('Legado', valido)]:
        conn.execute('INSERT INTO kit_retiradas(kit_id,responsavel_id,data_saida,status,devolucao_json) VALUES (?,?,?,?,?)',
                     (kid, fid, '2026-09-18', status, conteudo))
    conn.commit()
    return fid


def test_resumo_separa_estados_e_nao_muda_arquivos(conn):
    fid = preparar(conn)
    antes = list(map(tuple, conn.execute('SELECT * FROM kit_retiradas')))
    resumo = resumo_kits_por_responsavel(conn)[fid]
    assert resumo == dict(ocorrencias=1.5, a_conferir=2, aguardando_aprovacao=1, em_campo=1, devolvidos=2)
    pessoa = next(s for s in db.get_analise(conn) if s['funcionario']['id'] == fid)
    assert pessoa['kits'] == resumo
    assert pessoa['perdas_kit'] == 1.5
    assert list(map(tuple, conn.execute('SELECT * FROM kit_retiradas'))) == antes


def test_tela_alerta_subtotal_incompleto(client):
    conn = db.get_conn()
    try:
        preparar(conn)
    finally:
        conn.close()
    resposta = client.get('/analise-funcionarios')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert '2 retirada(s) de kit a conferir.' in html
    assert 'O valor acima não é um total completo.' in html
    assert '1,50' in html
    assert 'Aguardando aprovação:' in html
