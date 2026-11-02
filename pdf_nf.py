"""pdf_nf. gerador de documento A4 no estilo NOTA FISCAL (reportlab).

Layout limpo, sem enfeites: cabeçalho com dados da empresa + caixa do documento
(título/número/data), bloco do destinatário, tabela de itens, total e assinaturas.
Reaproveitado por comprovantes (retirada, kit, saída p/ obra, ficha de EPI).

IMPORTANTE: reportlab é importado SOB DEMANDA (dentro de build_nf_pdf). Importar
este módulo NÃO exige reportlab instalado. só GERAR um PDF exige. Assim, se a
produção (PythonAnywhere) ainda não tiver `pip install reportlab`, apenas a
exportação de PDF falha (com erro claro), e o restante do app sobe normal.

API:
    build_nf_pdf(titulo=..., numero=..., data=..., dest_titulo=..., dest_linhas=[...],
                 colunas=[...], linhas=[(...)], total=("Total","R$ 0,00"),
                 rodape="...", assinaturas=["Responsável", "Recebido por"]) -> bytes
"""
from io import BytesIO

from constants import EMPRESA


def build_nf_pdf(*, titulo, numero, data, dest_titulo, dest_linhas,
                 colunas, linhas, total=None, col_widths_mm=None,
                 rodape=None, assinaturas=None):
    """Monta o PDF e devolve os bytes. Importa reportlab aqui (lazy)."""
    from html import escape
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )

    INK = colors.HexColor("#111827")
    MUTED = colors.HexColor("#6b7280")
    LINE = colors.HexColor("#9ca3af")
    BAND = colors.HexColor("#f3f4f6")
    PAGE_W = 180 * mm  # A4 (210) menos 2×15mm de margem

    styles = getSampleStyleSheet()
    H_EMP = ParagraphStyle("emp", parent=styles["Normal"], fontName="Helvetica-Bold",
                           fontSize=13, textColor=INK, leading=15)
    SUB = ParagraphStyle("sub", parent=styles["Normal"], fontName="Helvetica",
                         fontSize=8.5, textColor=MUTED, leading=11)
    DOC_T = ParagraphStyle("doct", parent=styles["Normal"], fontName="Helvetica-Bold",
                           fontSize=11, textColor=INK, leading=13, alignment=TA_CENTER)
    DOC_S = ParagraphStyle("docs", parent=styles["Normal"], fontName="Helvetica",
                           fontSize=9, textColor=INK, leading=12, alignment=TA_CENTER)
    LABEL = ParagraphStyle("label", parent=styles["Normal"], fontName="Helvetica-Bold",
                           fontSize=8, textColor=MUTED, leading=11)
    BODY = ParagraphStyle("body", parent=styles["Normal"], fontName="Helvetica",
                          fontSize=9.5, textColor=INK, leading=13)
    TH = ParagraphStyle("th", parent=styles["Normal"], fontName="Helvetica-Bold",
                        fontSize=8.5, textColor=INK, leading=11)
    TD = ParagraphStyle("td", parent=styles["Normal"], fontName="Helvetica",
                        fontSize=8.5, textColor=INK, leading=11)
    TD_R = ParagraphStyle("tdr", parent=TD, alignment=TA_RIGHT)
    SMALL = ParagraphStyle("small", parent=styles["Normal"], fontName="Helvetica",
                           fontSize=8, textColor=MUTED, leading=11)

    def texto(value):
        return escape(str(value if value is not None else ''), quote=False).replace('\n', '<br/>')

    def _header():
        emp = [Paragraph(texto(EMPRESA.get("nome_fantasia") or EMPRESA.get("razao_social", "")), H_EMP)]
        linhas_emp = [
            EMPRESA.get("razao_social", ""),
            f"CNPJ: {EMPRESA.get('cnpj','')}" + (f"  •  {EMPRESA.get('regime')}" if EMPRESA.get("regime") else ""),
            EMPRESA.get("endereco", ""),
        ]
        contato = "  ".join(x for x in (EMPRESA.get("telefone"), EMPRESA.get("email")) if x)
        if contato:
            linhas_emp.append(contato)
        for ln in linhas_emp:
            if ln:
                emp.append(Paragraph(texto(ln), SUB))
        caixa = Table(
            [[Paragraph("DOCUMENTO", LABEL)],
             [Paragraph(texto(titulo), DOC_T)],
             [Paragraph(texto(f"Nº {numero}"), DOC_S)],
             [Paragraph(texto(f"Data: {data}"), DOC_S)]],
            colWidths=[60 * mm],
            style=TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.8, LINE),
                ("BACKGROUND", (0, 0), (0, 0), BAND),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]),
        )
        return Table([[emp, caixa]], colWidths=[PAGE_W - 60 * mm, 60 * mm],
                     style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))

    def _dest_box():
        cells = [[Paragraph(texto(dest_titulo), LABEL)]]
        for ln in dest_linhas:
            if ln:
                cells.append([Paragraph(texto(ln), BODY)])
        return Table(cells, colWidths=[PAGE_W], style=TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, LINE),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))

    def _itens_table():
        n = len(colunas)
        if col_widths_mm:
            widths = [w * mm for w in col_widths_mm]
        else:
            first = 0.40 * PAGE_W
            rest = (PAGE_W - first) / max(1, n - 1)
            widths = [first] + [rest] * (n - 1)
        right_cols = {i for i, c in enumerate(colunas)
                      if any(k in c for k in ("R$", "Valor", "Qtd", "Total"))}
        head = [Paragraph(texto(c), TH) for c in colunas]
        body = []
        for row in linhas:
            body.append([Paragraph(texto(c),
                                   TD_R if i in right_cols else TD)
                         for i, c in enumerate(row)])
        data_rows = [head] + (body or [[Paragraph("Não informado", TD)] + [Paragraph("", TD)] * (n - 1)])
        t = Table(data_rows, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), BAND),
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor("#e5e7eb")),
            ("BOX", (0, 0), (-1, -1), 0.6, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t

    def _assinaturas(labels):
        cols = len(labels)
        cells = [[Paragraph("_" * 34, SMALL) for _ in labels],
                 [Paragraph(texto(lbl), SMALL) for lbl in labels]]
        return Table(cells, colWidths=[PAGE_W / cols] * cols, style=TableStyle([
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, 0), 22), ("TOPPADDING", (0, 1), (-1, 1), 2),
        ]))

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
        title=f"{titulo} {numero}", author=EMPRESA.get("nome_fantasia", "Solutions Pinturas"),
    )
    story = [
        _header(), Spacer(1, 6),
        HRFlowable(width="100%", thickness=1, color=LINE), Spacer(1, 8),
        _dest_box(), Spacer(1, 10),
        _itens_table(),
    ]
    if total:
        story += [Spacer(1, 6), Table(
            [[Paragraph(f"<b>{texto(total[0])}</b>", BODY), Paragraph(f"<b>{texto(total[1])}</b>", TD_R)]],
            colWidths=[PAGE_W - 45 * mm, 45 * mm],
            style=TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                ("BACKGROUND", (0, 0), (-1, -1), BAND),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]),
        )]
    encerramento = []
    if rodape:
        encerramento += [Spacer(1, 10), Paragraph(texto(rodape), SMALL)]
    if assinaturas:
        encerramento += [Spacer(1, 6), _assinaturas(assinaturas)]
    if encerramento:
        story.append(KeepTogether(encerramento))
    def identificar_pagina(canvas, documento):
        canvas.saveState()
        legenda = Paragraph(texto(f'{titulo} - Nº {numero} - Página {documento.page}'), SMALL)
        legenda.wrap(PAGE_W, 12 * mm)
        legenda.drawOn(canvas, 15 * mm, 6 * mm)
        canvas.restoreState()

    doc.build(story, onFirstPage=identificar_pagina, onLaterPages=identificar_pagina)
    return buf.getvalue()


def build_diario_pdf(d, fotos_paths=None):
    """PDF do Diário de Obra (layout profissional em blocos, com fotos).

    `d` = dict de database.get_diario. `fotos_paths` = lista de tuplas
    (caminho_absoluto, legenda) das fotos existentes em disco.
    reportlab importado sob demanda (mesma regra de build_nf_pdf).
    """
    from brasil import data_br
    from services.relatorios_diarios import percentual_texto, ausencia_pendencias_texto
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (
        HRFlowable, Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )

    INK = colors.HexColor("#111827")
    MUTED = colors.HexColor("#6b7280")
    LINE = colors.HexColor("#9ca3af")
    BAND = colors.HexColor("#f3f4f6")
    PAGE_W = 180 * mm

    styles = getSampleStyleSheet()
    H_EMP = ParagraphStyle("emp", parent=styles["Normal"], fontName="Helvetica-Bold",
                           fontSize=13, textColor=INK, leading=15)
    SUB = ParagraphStyle("sub", parent=styles["Normal"], fontName="Helvetica",
                         fontSize=8.5, textColor=MUTED, leading=11)
    DOC_T = ParagraphStyle("doct", parent=styles["Normal"], fontName="Helvetica-Bold",
                           fontSize=11, textColor=INK, leading=13, alignment=TA_CENTER)
    DOC_S = ParagraphStyle("docs", parent=styles["Normal"], fontName="Helvetica",
                           fontSize=9, textColor=INK, leading=12, alignment=TA_CENTER)
    SEC = ParagraphStyle("sec", parent=styles["Normal"], fontName="Helvetica-Bold",
                         fontSize=9.5, textColor=INK, leading=12, keepWithNext=True)
    BODY = ParagraphStyle("body", parent=styles["Normal"], fontName="Helvetica",
                          fontSize=9, textColor=INK, leading=12)
    SMALL = ParagraphStyle("small", parent=styles["Normal"], fontName="Helvetica",
                           fontSize=8, textColor=MUTED, leading=11)

    def _data_br(iso):
        return data_br(iso) or ''

    # Paragraph do reportlab interpreta mini-XML: '&', '<', '>' em texto do usuário
    # (ex.: cliente "Silva & Cia") derrubam o parser. esc() neutraliza.
    from xml.sax.saxutils import escape as _xml_escape

    def esc(v):
        return _xml_escape(str(v)).replace('\r\n','\n').replace('\r','\n').replace('\n','<br/>') if v is not None else ""

    def _header():
        emp = [Paragraph(esc(EMPRESA.get("nome_fantasia") or EMPRESA.get("razao_social", "")), H_EMP)]
        for ln in (EMPRESA.get("razao_social", ""),
                   f"CNPJ: {EMPRESA.get('cnpj', '')}",
                   EMPRESA.get("endereco", "")):
            if ln:
                emp.append(Paragraph(esc(ln), SUB))
        caixa = Table(
            [[Paragraph("DOCUMENTO", SUB)],
             [Paragraph("Diário de Obra", DOC_T)],
             [Paragraph(f"Nº {esc(d.get('numero', ''))}", DOC_S)],
             [Paragraph(f"Data: {esc(_data_br(d.get('data')))}", DOC_S)],
             [Paragraph(f"Situação: {esc(d.get('status') or 'Não informada')}", DOC_S)]],
            colWidths=[60 * mm],
            style=TableStyle([
                ("BOX", (0, 0), (-1, -1), 0.8, LINE),
                ("BACKGROUND", (0, 0), (0, 0), BAND),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
        return Table([[emp, caixa]], colWidths=[PAGE_W - 60 * mm, 60 * mm],
                     style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))

    def _info_box():
        cliente = d.get("cliente_nome") or d.get("obra_cliente_txt") or "Não informado"
        horario = (f"{d.get('hora_inicio') or 'Não informado'} às {d.get('hora_fim') or 'Não informado'}"
                   if d.get('hora_inicio') or d.get('hora_fim') else "Não informado")
        rows = [
            ("Cliente", cliente, "Obra", d.get("obra_nome", "Não informado")),
            ("Setor", d.get("setor_nome") or "Não informado", "Equipe", d.get("equipe_nome") or "Não informado"),
            ("Horário", horario,
             "Clima", d.get("clima") or "Não informado"),
            ("Status da área", d.get("status_area") or "Não informado",
             "Responsável", d.get("responsavel") or "Não informado"),
        ]
        cells = []
        for a, b, c, e in rows:
            cells.append([Paragraph(f"<b>{a}:</b> {esc(b)}", BODY),
                          Paragraph(f"<b>{c}:</b> {esc(e)}", BODY)])
        return Table(cells, colWidths=[PAGE_W / 2] * 2, style=TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, LINE),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ]))

    def _lista(titulo, itens):
        if not itens:
            return []
        flow = [Spacer(1, 8), Paragraph(titulo, SEC), Spacer(1, 3)]
        for it in itens:
            flow.append(Paragraph(f"• {esc(it)}", BODY))
        return flow

    story = [_header(), Spacer(1, 6),
             HRFlowable(width="100%", thickness=1, color=LINE), Spacer(1, 8),
             _info_box()]

    if (d.get("resumo") or "").strip():
        story += [Spacer(1, 8), Paragraph("Resumo geral", SEC), Spacer(1, 3),
                  Paragraph(esc(d["resumo"]), BODY)]

    story += _lista("Serviços executados", [
        s["descricao"] + (f". {s['local_especifico']}" if s.get("local_especifico") else "")
        + percentual_texto(s.get('percentual'))
        for s in d.get("servicos", [])])

    story += _lista("Materiais / cores utilizadas", [
        m["material"]
        + (f". {m['quantidade']} {m.get('unidade', '')}".rstrip() if m.get("quantidade") else "")
        + (f". cor: {m['cor']}" if m.get("cor") else "")
        for m in d.get("materiais", [])])

    story += _lista("Efetivo", [
        e["nome"] + (f" ({e['funcao_dia']})" if e.get("funcao_dia") else "")
        + (f". {e['hora_inicio']} às {e['hora_fim']}"
           if e.get("hora_inicio") and e.get("hora_fim") else "")
        for e in d.get("efetivo", [])])

    if (d.get("equipamentos") or "").strip():
        story += _lista("Equipamentos / ferramentas",
                        [ln.strip() for ln in d["equipamentos"].splitlines() if ln.strip()])

    # dds/epis: None = não informado (rascunho). não vira "Não" no documento.
    def _simnao(v):
        return "Não informado" if v is None else ("Sim" if v else "Não")
    seg = [
        f"DDS realizado: {_simnao(d.get('dds'))}"
        + (f". tema: {d['dds_tema']}" if d.get("dds_tema") else ""),
        f"EPIs conferidos: {_simnao(d.get('epis'))}",
        f"Área isolada/sinalizada: {'Sim' if d.get('area_isolada') else 'Não'}",
    ]
    extras = [nome for flag, nome in (
        (d.get("trabalho_altura"), "Trabalho em altura"),
        (d.get("plataforma"), "Plataforma aérea"),
        (d.get("andaime"), "Andaime"),
        (d.get("escada"), "Escada")) if flag]
    if extras:
        seg.append("Recursos: " + ", ".join(extras))
    seg.append(f"Incidente/acidente: {'SIM' if d.get('houve_incidente') else 'Não'}")
    if d.get("obs_seguranca"):
        seg.append(f"Observações: {d['obs_seguranca']}")
    story += _lista("Segurança / DDS", seg)

    if d.get("pendencias"):
        story += _lista("Pendências / interferências", [
            p["descricao"] + (f" [{p['tipo']}]" if p.get("tipo") else "")
            + (f". resp.: {p['responsavel_solucao']}" if p.get("responsavel_solucao") else "")
            + (f". prazo: {_data_br(p['prazo'])}" if p.get('prazo') else '')
            + f". {p.get('status', 'Aberta')}"
            for p in d["pendencias"]])
    else:
        story += _lista("Pendências / interferências", [ausencia_pendencias_texto(d)])

    # Galeria de fotos (2 por linha), com legenda.
    fotos = list(fotos_paths or [])
    if fotos:
        story += [Spacer(1, 10), Paragraph("Fotos", SEC), Spacer(1, 4)]
        FOTO_W = (PAGE_W - 8 * mm) / 2
        linha = []
        for path, legenda in fotos:
            try:
                # Decodifica de fato AQUI (dentro do try): o reportlab só decodifica
                # a imagem no doc.build() (fora de try). uma foto truncada/corrompida
                # derrubaria a geração inteira (500). Se falhar, pula esta foto.
                try:
                    from PIL import Image as _PILImage
                    with _PILImage.open(path) as _im:
                        _im.load()
                except ImportError:
                    pass  # sem Pillow: reportlab lida com JPEG nativamente
                img = ImageReader(path)
                iw, ih = img.getSize()
                escala = min(FOTO_W / iw, 70 * mm / ih)
                cel = [Image(path, width=iw * escala, height=ih * escala),
                       Paragraph(esc(legenda or ""), SMALL)]
            except Exception:
                cel = [Paragraph(f"(foto indisponível: {esc(legenda or '')})", SMALL)]
            linha.append(cel)
            if len(linha) == 2:
                story.append(Table([linha], colWidths=[FOTO_W + 4 * mm] * 2,
                                   style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                                     ("TOPPADDING", (0, 0), (-1, -1), 4)])))
                linha = []
        if linha:
            # Nº ímpar de fotos: célula vazia de preenchimento precisa ser uma
            # string simples "" (o reportlab não sabe embrulhar uma lista [""]).
            story.append(Table([linha + [""]], colWidths=[FOTO_W + 4 * mm] * 2,
                               style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                                 ("TOPPADDING", (0, 0), (-1, -1), 4)])))

    # Validação/assinaturas + carimbo de aprovação.
    rodape = []
    if d.get("status") == "Aprovado":
        rodape.append(f"Aprovado por {esc(d.get('aprovado_por', ''))} em "
                      f"{esc(_data_br(d.get('data_aprovacao')))}")
    story += [Spacer(1, 10)]
    if rodape:
        story.append(Paragraph(" • ".join(rodape), SMALL))
    cells = [[Paragraph("_" * 34, SMALL), Paragraph("_" * 34, SMALL)],
             [Paragraph("Responsável Solutions", SMALL),
              Paragraph("Supervisor / Cliente", SMALL)]]
    story.append(Table(cells, colWidths=[PAGE_W / 2] * 2, style=TableStyle([
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, 0), 22), ("TOPPADDING", (0, 1), (-1, 1), 2)])))

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=14 * mm, bottomMargin=14 * mm,
        title=f"Diário de Obra {d.get('numero', '')}",
        author=EMPRESA.get("nome_fantasia", "Solutions Pinturas"))
    def identificar_pagina(canvas, documento):
        canvas.saveState()
        legenda = Paragraph(esc(f"Diário {d.get('numero', '')} - {d.get('status') or 'Situação não informada'} - Página {documento.page}"), SMALL)
        legenda.wrap(PAGE_W, 12 * mm)
        legenda.drawOn(canvas, 15 * mm, 6 * mm)
        canvas.restoreState()

    doc.build(story, onFirstPage=identificar_pagina, onLaterPages=identificar_pagina)
    return buf.getvalue()
