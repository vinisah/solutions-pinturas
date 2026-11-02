import json
import pytest
import database as db
from services.relatorios import detalhar_kit


@pytest.mark.parametrize('conteudo', ['{ruim', '{}', '[1]', 'null'])
def test_estrutura_invalida_tem_aviso(conteudo):
    rel = detalhar_kit({'itens_json': conteudo})
    assert rel['itens_a_conferir']
    assert rel['itens'] == []
    assert rel['data_saida_texto'] == 'A conferir'


@pytest.mark.parametrize('quantidade', [None, 'inválida', 0, -2, True, 'NaN'])
def test_quantidade_invalida_nao_e_zero_nem_alternativa(quantidade):
    rel = detalhar_kit({'itens_json': json.dumps([
        {'nome': 'Material', 'quantidade': quantidade, 'qtd': 99}])})
    assert rel['itens_a_conferir']
    assert rel['itens'][0]['quantidade_texto'] == 'A conferir'


def test_aliases_e_formato_brasileiro():
    rel = detalhar_kit({'data_saida': '2026-09-18', 'itens_json': json.dumps([
        {'item_nome': 'Tinta', 'qtd': '1,5'}, {'label': 'Rolo', 'quantidade': 2}])})
    assert not rel['itens_a_conferir']
    assert rel['data_saida_texto'] == '18/09/2026'
    assert [(i['nome_texto'], i['quantidade_texto']) for i in rel['itens']] == [
        ('Tinta', '1,50'), ('Rolo', '2,00')]


@pytest.mark.parametrize('conteudo', ['{}', '[{"item_nome":"Tinta","quantidade":"1,5"}]'])
def test_tela_e_pdf_mesma_informacao(client, monkeypatch, conteudo):
    import routes.kits as rotas
    monkeypatch.setattr(db, 'get_relatorio_kit', lambda *a: dict(
        id=1, kit_nome='Kit fictício', itens_json=conteudo, data_saida=None))
    capturado = {}
    def pdf(**kwargs):
        capturado.update(kwargs)
        return b'%PDF teste'
    monkeypatch.setattr(rotas, 'build_nf_pdf', pdf)
    html = client.get('/relatorio/kit/1').get_data(as_text=True)
    assert 'A conferir' in html
    assert 'descontados automaticamente' not in html
    assert client.get('/relatorio/kit/1/pdf').status_code == 200
    assert capturado['data'] == 'A conferir'
    assert 'dados incompletos' in capturado['rodape']
    if conteudo == '{}':
        assert 'Nenhum item registrado' not in html
        assert capturado['linhas'] == [('Itens a conferir', '')]
    else:
        assert 'Tinta' in html and '1,50' in html
        assert capturado['linhas'] == [('Tinta', '1,50')]


@pytest.mark.parametrize('itens', [
    [], [{'nome': 'Tinta'}], [{'nome': 'Tinta', 'quantidade': None}],
    [{'quantidade': 1}], [{'nome': 'Tinta', 'quantidade': 0, 'qtd': 3}],
    [{'nome': 'Tinta', 'quantidade': '1,5'}, {'nome': 'Rolo', 'quantidade': None}],
])
def test_central_e_detalhe_conferem_mesmos_itens(client, monkeypatch, itens):
    from services.relatorios import preparar_kit
    registro = dict(id=1, kit_nome='Kit incompleto', itens_json=json.dumps(itens), data_saida='inválida')
    original = dict(registro)
    resumo = preparar_kit(registro)
    detalhe = detalhar_kit(registro)
    assert resumo['itens_a_conferir'] and detalhe['itens_a_conferir']
    assert resumo['itens'] == detalhe['itens']
    assert resumo['data_saida_texto'] == 'A conferir'
    assert registro == original
    monkeypatch.setattr(db, 'get_relatorios_kit', lambda *a, **k: [registro])
    resposta = client.get('/relatorios')
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'Itens a conferir' in html
    assert '>inválida<' not in html
