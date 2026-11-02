import pytest
import database as db
from services.relatorios import preparar_movimento, preparar_kit


@pytest.mark.parametrize('tipo,quantidade,texto',[
    ('Entrada',1.5,'+1,50'),('Saída','2,5','-2,50'),
    ('Ajuste',-3,'-3,00'),('Ajuste',4,'+4,00'),('Ajuste',0,'0,00'),
    ('Entrada',-1,'A conferir'),('Saída','inválido','A conferir'),
    ('Legado',2,'A conferir'),('Entrada',None,'A conferir')])
def test_sinal_reflete_tipo_registrado(tipo,quantidade,texto):
    m = preparar_movimento(dict(tipo=tipo,quantidade=quantidade))
    assert m['quantidade_texto']==texto
    assert m['quantidade']==quantidade


@pytest.mark.parametrize('conteudo',[None,'{ruim','{}','[1]'])
def test_kit_invalido_nao_parece_sem_itens(conteudo):
    assert preparar_kit({'itens_json':conteudo,'itens':[]})['itens_a_conferir']


def test_kit_lista_valida():
    assert not preparar_kit({'itens_json':'[{"item_nome":"Tinta","quantidade":"1,5"}]'})['itens_a_conferir']


def test_central_exibe_entradas_ajustes_e_situacao_documental(client,monkeypatch):
    monkeypatch.setattr(db,'get_documentos_retirada',lambda *a,**k:[dict(numero='RET-DEMO',versao=3,
        situacao='Anulado',movimentacao_id=1,data='2026-09-18')])
    monkeypatch.setattr(db,'get_relatorios_kit',lambda *a,**k:[dict(id=1,kit_nome='Kit legado',itens_json='{ruim')])
    monkeypatch.setattr(db,'get_estoque_movimentos',lambda *a,**k:[
        dict(produto='Entrada fictícia',tipo='Entrada',quantidade=1.5,unidade_snapshot='L',timestamp='2026-09-18T12:34:00'),
        dict(produto='Ajuste fictício',tipo='Ajuste',quantidade=-2,unidade_snapshot='UN',timestamp='2026-09-18T12:34:00')])
    resposta=client.get('/relatorios')
    assert resposta.status_code==200
    html=resposta.get_data(as_text=True)
    assert '+1,50 L' in html and '-2,00 UN' in html
    assert '--2' not in html
    assert '18/09/2026 12:34' in html
    assert 'Versão 3 · Anulado' in html
    assert 'Itens a conferir' in html
