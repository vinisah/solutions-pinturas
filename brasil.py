"""Padrões brasileiros compartilhados por telas, documentos e regras de negócio.

Persistência: datas ISO e números sem formatação. Exibição: pt-BR.
Números com vírgula aceitam agrupamento brasileiro; números com ponto sem
vírgula mantêm o significado decimal dos campos HTML e das APIs.
"""
import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("America/Sao_Paulo")


def agora_br():
    """Horário local de Brasília sem offset, compatível com o banco existente."""
    return dt.datetime.now(FUSO).replace(tzinfo=None)


def hoje_br():
    return agora_br().date()


def parse_numero(value):
    """Rejeita entrada inválida; não transforma erro de digitação em zero."""
    if isinstance(value, bool) or value is None:
        raise ValueError("Informe um número válido.")
    if isinstance(value, str):
        value = value.strip().replace("\u00a0", " ")
        if value.startswith("R$"):
            value = value[2:].strip()
        if "," in value:
            if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+", value):
                raise ValueError("Use números como 10,50 ou 1.234,56.")
            value = value.replace(".", "").replace(",", ".")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Informe um número válido.") from None
    if not math.isfinite(number):
        raise ValueError("Informe um número finito.")
    return number


def numero_seguro(value, default=0.0):
    """Conversão tolerante para dados legados e campos opcionais."""
    if value is None or value == "":
        return default
    try:
        return parse_numero(value)
    except ValueError:
        return default


def numero_br(value, casas=2):
    number = numero_seguro(value)
    return f"{number:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def moeda_br(value):
    return "R$ " + numero_br(value, 2)


def data_iso(value, *, obrigatoria=False, campo="Data"):
    """Valida datas reais; aceita dd/mm/aaaa e a representação ISO dos formulários."""
    if value is None or str(value).strip() == "":
        if obrigatoria:
            raise ValueError(f"{campo}: informe a data.")
        return ""
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
            return dt.datetime.strptime(text, "%d/%m/%Y").date().isoformat()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return dt.date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    raise ValueError(f"{campo}: informe uma data válida no formato dd/mm/aaaa.")


def data_br(value):
    if not value:
        return value
    text = str(value).strip()
    try:
        return dt.date.fromisoformat(data_iso(text[:10])).strftime("%d/%m/%Y")
    except ValueError:
        return value  # histórico legado continua legível


def data_hora_br(value):
    if not value:
        return value
    try:
        parsed = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if parsed.tzinfo:
            parsed = parsed.astimezone(FUSO)
        return parsed.strftime("%d/%m/%Y %H:%M")
    except (ValueError, TypeError):
        return data_br(value)
