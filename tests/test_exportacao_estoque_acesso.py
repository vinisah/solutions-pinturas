"""CSV de estoque deve respeitar a visibilidade financeira da listagem."""
import csv
import io
import pytest
import database as db


def ler(resposta):
    assert resposta.status_code == 200
    assert resposta.data.startswith(b'\xef\xbb\xbf')
    return list(csv.reader(io.StringIO(resposta.data.decode('utf-8-sig')), delimiter=';'))


def item(quantidade=1.5, preco=1234.56):
    return dict(id=99, produto='=Nome fictício', categoria='Tinta', unidade='L',
                quantidade=quantidade, estoque_min=2.5, preco_unit=preco, fornecedor='Fornecedor')


def test_operador_exporta_sem_colunas_financeiras(client_user, monkeypatch):
    tc, _, _ = client_user
    monkeypatch.setattr(db, 'get_estoque', lambda conn: [item()])
    linhas = ler(tc.get('/exportar/estoque'))
    assert linhas[0] == ['ID','Produto','Categoria','Unidade','Quantidade','Mínimo','Fornecedor']
    assert linhas[1] == ['99',"'=Nome fictício",'Tinta','L','1,5','2,5','Fornecedor']


def test_admin_exporta_valores_brasileiros(client, monkeypatch):
    monkeypatch.setattr(db, 'get_estoque', lambda conn: [item()])
    linhas = ler(client.get('/exportar/estoque'))
    assert 'Preço Unit.' in linhas[0] and 'Total' in linhas[0]
    assert linhas[1][6:8] == ['1234,56','1851,84']
    assert linhas[1][1] == "'=Nome fictício"


@pytest.mark.parametrize('valor', [None, 'ilegível', 'NaN', -1])
def test_custo_invalido_nao_e_zero_nem_falha(client, monkeypatch, valor):
    monkeypatch.setattr(db, 'get_estoque', lambda conn: [item(preco=valor)])
    linhas = ler(client.get('/exportar/estoque'))
    assert linhas[1][6:8] == ['A conferir','A conferir']


def test_dados_textuais_brasileiros_legados(client, monkeypatch):
    monkeypatch.setattr(db, 'get_estoque', lambda conn: [item('1,5','10,50')])
    linhas = ler(client.get('/exportar/estoque'))
    assert linhas[1][4] == '1,5'
    assert linhas[1][6:8] == ['10,5','15,75']


def test_leitor_exporta_dados_sem_valores_financeiros(client_viewer):
    tc, _ = client_viewer
    resposta = tc.get('/exportar/estoque')
    assert resposta.status_code == 200
    assert 'Preço Unit.' not in resposta.get_data(as_text=True)
