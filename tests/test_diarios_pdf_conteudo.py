import pytest
from pdf_nf import build_diario_pdf


@pytest.fixture
def textos(monkeypatch):
    import reportlab.platypus as p
    original = p.Paragraph
    resultado = []
    def registrar(texto, *args, **kwargs):
        resultado.append(texto)
        return original(texto, *args, **kwargs)
    monkeypatch.setattr(p, 'Paragraph', registrar)
    return resultado


def test_percentuais_zero_decimais_e_data_brasileiros(textos):
    pdf = build_diario_pdf({'numero':'DIA-2026-001','data':'2026-09-18','status':'Rascunho',
        'servicos':[{'descricao':'Inicial','percentual':0},
                    {'descricao':'Parcial','percentual':50.5},
                    {'descricao':'Completo','percentual':100}]})
    assert pdf.startswith(b'%PDF')
    texto = '\n'.join(textos)
    assert 'Inicial (0%)' in texto
    assert 'Parcial (50,5%)' in texto
    assert 'Completo (100%)' in texto
    assert '18/09/2026' in texto
    assert 'Situação: Rascunho' in texto
    assert 'Página 1' in texto


@pytest.mark.parametrize('confirmado', [False, True])
def test_sem_pendencias_depende_de_confirmacao(textos, confirmado):
    build_diario_pdf({'sem_pendencias':confirmado})
    texto = '\n'.join(textos)
    assert ('Sem pendências no dia (confirmado).' in texto) == confirmado
    assert ('ausência ainda não confirmada' in texto) == (not confirmado)


def test_prazo_foto_ausente_e_texto_literal(textos):
    build_diario_pdf({'numero':'<b>original</b>', 'data':'<b>legada</b>',
        'resumo':'Primeira linha\nSegunda <b>literal</b> & Cia',
        'pendencias':[{'descricao':'Conferir','prazo':'2026-09-20'}]}, [(None, 'Foto ausente')])
    texto = '\n'.join(textos)
    assert 'prazo: 20/09/2026' in texto
    assert 'foto indisponível: Foto ausente' in texto
    assert 'Primeira linha<br/>Segunda &lt;b&gt;literal&lt;/b&gt; &amp; Cia' in texto
    assert 'Nº &lt;b&gt;original&lt;/b&gt;' in texto


def test_percentual_legado_invalido_fica_explicito(textos):
    build_diario_pdf({'servicos':[{'descricao':'Serviço','percentual':'inválido'}]})
    assert any('percentual inválido' in texto for texto in textos)


def test_texto_whatsapp_consistente_com_pdf():
    from database import diario_whatsapp_text
    texto = diario_whatsapp_text({'status':'Rascunho','data':'2026-09-18',
        'servicos':[{'descricao':'Pintura','percentual':50.5}, {'descricao':'Inicial','percentual':0}]})
    assert 'Situação: Rascunho' in texto
    assert '18/09/2026' in texto
    assert 'Pintura (50,5%)' in texto
    assert 'Inicial (0%)' in texto
    assert 'ausência ainda não confirmada' in texto
    assert 'Sem pendências no dia' not in texto
    assert 'confirmado' in diario_whatsapp_text({'sem_pendencias':1})


def test_foto_vertical_preserva_proporcao(tmp_path, monkeypatch):
    from PIL import Image
    import reportlab.platypus as p
    caminho = tmp_path/'foto.png'
    Image.new('RGB', (200, 800), 'blue').save(caminho)
    original = p.Image
    dimensoes = []
    def registrar(path, width, height):
        dimensoes.append((width, height))
        return original(path, width=width, height=height)
    monkeypatch.setattr(p, 'Image', registrar)
    build_diario_pdf({}, [(str(caminho), 'Vertical')])
    assert len(dimensoes) == 1
    assert dimensoes[0][0]/dimensoes[0][1] == pytest.approx(0.25)


def test_rota_pdf_nao_le_imagem_fora_da_pasta(client, monkeypatch):
    import database as db
    import pdf_nf
    from tests.test_diario import _obra
    conn = db.get_conn()
    try:
        did = db.create_diario(conn, {'obra_id':_obra(conn),'data':'2026-09-18'}, 'Conferente')
        db.add_diario_foto(conn, did, '../foto.png', 'Serviço executado', 'Foto legada', 'Conferente')
    finally:
        conn.close()
    recebidas = []
    def gerar(d, fotos):
        recebidas.extend(fotos)
        return b'%PDF-conferencia'
    monkeypatch.setattr(pdf_nf, 'build_diario_pdf', gerar)
    assert client.get(f'/diarios/{did}/pdf').status_code == 200
    assert recebidas == [(None, 'Foto legada')]
