import pytest
import services.apresentacao_epi as modulo

@pytest.mark.parametrize('qtd,texto', [('1,5','1,50'), (2,'2,00'), (None,'A conferir'), ('ilegível','A conferir'), (-1,'A conferir'), (0,'A conferir'), (float('inf'),'A conferir')])
def test_quantidades(qtd,texto):
    original={'quantidade':qtd,'unidade_snapshot':'UN','unidade':'CX','timestamp':'2026-09-18T12:34:00'}
    apresentado=modulo.preparar_entrega(original)
    assert apresentado['quantidade_texto']==texto
    assert apresentado['unidade']=='UN'
    assert original['unidade']=='CX'
    assert apresentado['data_texto']=='18/09/2026'
    assert apresentado['data_hora_texto']=='18/09/2026 12:34'

@pytest.mark.parametrize('unidade',[None,'', ' ', 10])
def test_unidade_ausente_nao_inferida(unidade):
    assert modulo.preparar_entrega({'unidade_snapshot':unidade,'unidade':'CX'})['unidade']=='Não registrada'

def test_offset_convertido_antes_da_data():
    apresentado=modulo.preparar_entrega({'timestamp':'2026-09-19T01:00:00+00:00'})
    assert apresentado['data_texto']=='18/09/2026'
    assert apresentado['data_hora_texto']=='18/09/2026 22:00'

@pytest.mark.parametrize('data',[None,'','inválida','2026-02-30'])
def test_data_desconhecida(data):
    resultado=modulo.preparar_entrega({'timestamp':data})
    assert resultado['data_texto']==resultado['data_hora_texto']=='A conferir'
