"""Helpers compartilhados entre routes/ e middleware.

Camada: usa db, auth, constants e Flask. Importado por routes/* e app.py.
"""
import csv
import io
import math
from flask import (request, redirect, url_for, flash, session, make_response,
                   render_template, g)

import database as db
import auth
from constants import MAX_STR_LEN
from brasil import numero_seguro, moeda_br, data_br, hoje_br
from formularios import validar_operacao
from exceptions import ValidationError


# ── Conexões ───────────────────────────────────────────────────────
def _conn():
    """Abre conexão SQLite. Caller fecha; o teardown do app fecha como rede de
    segurança qualquer conn que vazar no caminho de exceção (registra em g)."""
    c = db.get_conn()
    try:
        if not hasattr(g, "_conns"):
            g._conns = []
        g._conns.append(c)
    except RuntimeError:
        pass  # fora de contexto de app (não ocorre em rotas)
    return c


def _ip():
    """Retorna IP real do cliente (ProxyFix já resolveu X-Forwarded-For)."""
    return request.remote_addr


# ── Conversões seguras ─────────────────────────────────────────────
def _safe_float(value, default=0.0):
    """Converte para float sem levantar ValueError. SEC-19: rejeita não-finito
    (inf/nan, ex.: entrada 'inf' ou '1e999') devolvendo o default."""
    return numero_seguro(value, default)


def _safe_int(value, default=0):
    """Converte para int sem levantar ValueError."""
    try:
        return int(value or default)
    except (ValueError, TypeError):
        return default


# ── Sanitização de input ───────────────────────────────────────────
# SQL já é parametrizado (defesa primária). Estes helpers cortam payloads
# muito grandes ANTES do DB para limitar DoS/storage abuse.
def _clip_str(value, max_len=MAX_STR_LEN):
    """Retorna string truncada e strip. None/não-str → ''."""
    if value is None:
        return ""
    return str(value).strip()[:max_len]


# ── Flash + redirect ──────────────────────────────────────────────
def _not_found(msg, route, conn=None):
    """Helper: flash warning, fecha conn (se passada), redirect para rota."""
    flash(msg, "warning")
    if conn is not None:
        conn.close()
    return redirect(url_for(route))


# ── CSV export ─────────────────────────────────────────────────────
def _csv_safe(value):
    """SEC-13: neutraliza CSV/Formula injection. Prefixa aspa simples quando a
    célula começa com caractere de fórmula (= @ TAB CR), e também com + ou -
    QUANDO não for um número legítimo (ex.: '=SUM', '-cmd') — mas preserva
    números negativos/positivos (ex.: -150.00, +3) como número."""
    s = "" if value is None else str(value)
    if not s:
        return s
    # Checa o primeiro caractere NÃO-branco: ' =cmd' (espaço antes do '=') também
    # é avaliado como fórmula por alguns leitores após aparar o espaço.
    c = s.lstrip()[:1] or s[0]
    if c in ("=", "@", "\t", "\r"):
        return "'" + s
    if c in ("+", "-"):
        try:
            float(s.strip())  # número legítimo → mantém
            return s
        except ValueError:
            return "'" + s  # fórmula/comando começando com +/-
    return s

def _csv_response(filename, headers, rows):
    """Constrói Flask Response com CSV anexado (células neutralizadas — SEC-13)."""
    out = io.StringIO()
    w = csv.writer(out, delimiter=';')
    w.writerow([_csv_safe(h) for h in headers])
    # Valores numéricos reais usam vírgula decimal, sem separador de milhar.
    # Textos passam pela neutralização antes de abrir em planilhas.
    def cell(value):
        if isinstance(value, float):
            return str(value).replace('.', ',') if math.isfinite(value) else ''
        return _csv_safe(value)
    w.writerows([[cell(c) for c in row] for row in rows])
    resp = make_response(out.getvalue().encode('utf-8-sig'))
    resp.headers["Content-Type"]        = "text/csv; charset=utf-8-sig"
    resp.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return resp


def _pdf_response(filename, pdf_bytes, inline=False):
    """Constrói Flask Response com PDF anexado (ou inline para abrir no navegador)."""
    resp = make_response(pdf_bytes)
    resp.headers["Content-Type"]        = "application/pdf"
    disp = "inline" if inline else "attachment"
    # sanitiza + aspas o filename: remove CR/LF/aspas (anti header-injection)
    safe_name = str(filename).replace("\r", "").replace("\n", "").replace('"', "")
    resp.headers["Content-Disposition"] = f'{disp}; filename="{safe_name}"'
    return resp


def _brl(v):
    """Formata número como moeda BR: 1234.5 -> 'R$ 1.234,50'."""
    return moeda_br(v)


def _hoje():
    """Data de hoje em dd/mm/aaaa (cabeçalho dos PDFs)."""
    return hoje_br().strftime("%d/%m/%Y")


def _data_br(valor):
    """Converte data ISO (YYYY-MM-DD, com ou sem hora) para dd/mm/aaaa.
    Devolve o valor original se vazio ou não reconhecido — não quebra datas
    já no formato BR nem strings inesperadas."""
    return data_br(valor)


# ── Audit log ──────────────────────────────────────────────────────
def _audit(conn, acao):
    """Audit log de ação sensível. Reusa tabela access_log existente."""
    db.log_access(conn, session.get('user_id'), session.get('username', '?'),
                  _clip_str(acao, 200), _ip())


# ── Handlers DRY ───────────────────────────────────────────────────
def _delete_handler(get_fn, delete_fn, id_, label_field, audit_kind,
                    not_found_msg, success_label, redirect_endpoint):
    """Handler genérico para rotas de exclusão simples.

    label_field: chave do dict do item para extrair nome de exibição
                 (ex: 'nome', 'produto', 'label').
    audit_kind:  string usada no audit log
                 (ex: 'funcionario', 'estoque', 'kit').
    """
    conn = _conn()
    try:
        item = get_fn(conn, id_)
        if not item:
            flash(not_found_msg, "warning")
            return redirect(url_for(redirect_endpoint))
        delete_fn(conn, id_)
        label = item.get(label_field, '?')
        _audit(conn, f"DELETE {audit_kind} id={id_} {label_field}={label}")
        flash(f"{success_label} '{label}' excluído.", "success")
    finally:
        conn.close()
    return redirect(url_for(redirect_endpoint))


def _exportar_handler(get_fn, headers, row_fn, filename):
    """Handler genérico para rotas de exportação CSV."""
    conn  = _conn()
    try:
        items = get_fn(conn)
    finally:
        conn.close()
    rows = [row_fn(item) for item in items]
    return _csv_response(filename, headers, rows)


def _estoque_movimento_handler(id_, tipo):
    """Handler unificado para entrada/saída de estoque.

    tipo: 'entrada' ou 'saida'.
    """
    if tipo == 'entrada':
        origem_field   = 'origem'
        origem_default = 'Compra'
        label          = 'Entrada'
    else:
        origem_field   = 'destino'
        origem_default = 'Uso interno'
        label          = 'Saída'

    conn = _conn()
    item = db.get_estoque_item(conn, id_)
    if not item:
        return _not_found("Item não encontrado.", "estoque", conn)
    is_saida = (tipo == 'saida')
    tipo_item = item.get('tipo_item') or ('EPI' if item.get('epi') else 'Estoque')
    if item.get('epi') or (item.get('categoria') or '').strip().casefold() == 'epi':
        tipo_item = 'EPI'
    elif (item.get('categoria') or '').strip().casefold() in ('uniforme', 'uniformes'):
        tipo_item = 'Uniforme'
    is_epi = is_saida and tipo_item == 'EPI'
    is_uniforme = is_saida and tipo_item == 'Uniforme'
    entrega_funcionario = is_epi or is_uniforme
    voltar_endpoint = {
        'EPI': 'estoque_epis', 'Uniforme': 'estoque_uniformes'
    }.get(tipo_item, 'estoque')
    # Material comum sai para obra; EPI e Uniforme saem obrigatoriamente para
    # um funcionário ativo. Entradas não exigem destino.
    obras        = db.get_obras(conn) if (is_saida and not entrega_funcionario) else []
    funcionarios = db.get_funcionarios(conn, status='Ativo') if entrega_funcionario else []
    if request.method == "POST":
        qtd = _safe_float(request.form.get("quantidade"))
        obra_id = funcionario_id = None
        erro = None
        if qtd <= 0:
            erro = "Quantidade deve ser maior que zero."
        elif entrega_funcionario:
            funcionario_id = request.form.get("funcionario_id") or None
            if not db._funcionario_id_valida(conn, funcionario_id):
                erro = f"Selecione o funcionário que recebeu o {tipo_item}."
            elif is_epi and not (item.get('ca') or '').strip():
                erro = "Este EPI está sem CA. Cadastre o CA no item antes de entregar."
            elif is_uniforme and not (item.get('tamanho') or '').strip():
                erro = "Este uniforme está sem tamanho. Cadastre o tamanho antes de entregar."
        elif is_saida:
            obra_id = request.form.get("obra_id") or None
            if not db._obra_id_valida(conn, obra_id):
                erro = "Selecione a obra (centro de custo) desta saída."
        chave = None
        if not erro:
            try:
                chave = validar_operacao()
            except ValidationError as error:
                erro = str(error)
        if erro:
            flash(erro, "error")
        else:
            usuario = session.get('nome', session.get('username', 'Sistema'))
            if is_saida:
                if entrega_funcionario:
                    quem = (db.get_funcionario(conn, funcionario_id) or {}).get('nome', 'funcionário')
                    destino = f"{tipo_item} → {quem}"
                else:
                    obra_nome = next((o['nome'] for o in obras
                                      if str(o['id']) == str(obra_id)), 'obra')
                    destino = f"Obra: {obra_nome}"
                ok, msg = db.registrar_saida_estoque(
                    conn, id_, qtd, destino, request.form.get("referencia", ""),
                    usuario, obra_id=obra_id, funcionario_id=funcionario_id, chave=chave)
            else:
                ok, msg = db.registrar_entrada_estoque(
                    conn, id_, qtd, request.form.get(origem_field, origem_default),
                    request.form.get("referencia", ""), usuario, chave=chave)
            if ok:
                flash(msg or f"{label} de {qtd:g} {item['unidade']} registrada.", "success")
                conn.close()
                return redirect(url_for(voltar_endpoint))
            flash(msg, "error")
    from services.visibilidade_financeira import para_perfil
    historico = [para_perfil(r, auth.can('estoque.financeiro'))
                 for r in db.get_estoque_movimentos_item(conn, id_, 20)]
    conn.close()
    return render_template("form_estoque_mov.html", item=item, tipo=label,
                           historico=historico, obras=obras,
                           funcionarios=funcionarios, is_epi=is_epi,
                           is_uniforme=is_uniforme,
                           entrega_funcionario=entrega_funcionario,
                           voltar_endpoint=voltar_endpoint)


def _handle_lista_simples(get_fn, insert_fn, delete_fn, singular, plural,
                          endpoint, icon, voltar='ferramentas'):
    """Handler genérico para CRUD de listas simples. DRY p/ categoria + marca."""
    conn = _conn()
    try:
        if request.method == "POST":
            acao = _clip_str(request.form.get("acao", ""), 10)
            nome = _clip_str(request.form.get("nome", ""), 100)
            if acao == "add" and nome:
                ok = insert_fn(conn, nome)
                flash(f"{singular} '{nome}' adicionada!" if ok else f"{singular} '{nome}' já existe.",
                      "success" if ok else "warning")
            elif acao == "del" and nome:
                delete_fn(conn, nome)
                flash(f"{singular} '{nome}' removida.", "success")
            return redirect(url_for(endpoint))
        itens = get_fn(conn)
        return render_template("lista_simples.html",
                               itens=itens, singular=singular, plural=plural,
                               endpoint=endpoint, icon=icon, voltar=voltar)
    finally:
        conn.close()
