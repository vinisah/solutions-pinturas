from pdf_nf import build_nf_pdf


def test_campos_livres_nao_interpretam_tags_ou_imagens():
    texto = 'Peça <modelo> & revisão <img src="arquivo-inexistente.png">'
    pdf = build_nf_pdf(titulo='Comprovante', numero='DEMO-1', data='18/09/2026',
        dest_titulo='Responsável', dest_linhas=[texto], colunas=['Ferramenta', 'Origem'],
        linhas=[(texto, 'Depósito')], rodape=texto, assinaturas=[texto], total=('Total', texto))
    assert pdf.startswith(b'%PDF-')
    assert len(pdf) > 1000
