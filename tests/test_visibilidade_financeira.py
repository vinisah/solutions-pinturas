from services.visibilidade_financeira import para_perfil,dados_cadastro


def test_nao_modifica_auditoria_ou_dados_originais():
    registro={'tipo':'Cadastro','referencia':'produto: A; B → C; preco_unit: 1 → 5','valor_unit':5,'valor_total':0,'produto':'Teste'}
    publico=para_perfil(registro)
    assert 'valor_unit' not in publico and 'valor_total' not in publico
    assert publico['produto']=='Teste'
    assert 'preco_unit' not in publico['referencia']
    assert registro['valor_unit']==5 and 'preco_unit' in registro['referencia']
    admin=para_perfil(registro,True)
    assert admin==registro and admin is not registro


def test_operacao_fisica_preserva_referencia():
    r={'tipo':'Saída','referencia':'Pedido 123','quantidade':2,'valor_unit':5}
    assert para_perfil(r)=={'tipo':'Saída','referencia':'Pedido 123','quantidade':2}


def test_formulario_filtra_preco_sem_alterar_entrada():
    dados={'produto':'Produto','preco_unit':'999'}
    assert dados_cadastro(dados)=={'produto':'Produto'}
    assert dados_cadastro(dados,True)==dados
    assert dados['preco_unit']=='999'
