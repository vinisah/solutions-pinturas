"""Testes para funções puras de helpers.py: _safe_float, _safe_int, _clip_str."""
import pytest
import helpers


# ── _safe_float ────────────────────────────────────────────────────
class TestSafeFloat:
    def test_none_retorna_default(self):
        assert helpers._safe_float(None) == 0.0

    def test_string_vazia_retorna_default(self):
        assert helpers._safe_float("") == 0.0

    def test_string_nao_numerica_retorna_default(self):
        assert helpers._safe_float("abc") == 0.0

    def test_string_mal_formada_retorna_default(self):
        assert helpers._safe_float("1.5.7") == 0.0

    def test_string_numerica_valida(self):
        assert helpers._safe_float("1.5") == 1.5

    def test_inteiro(self):
        assert helpers._safe_float(10) == 10.0

    def test_float_negativo(self):
        assert helpers._safe_float(-5.5) == -5.5

    def test_notacao_cientifica(self):
        assert helpers._safe_float("1e3") == 1000.0

    def test_default_customizado(self):
        assert helpers._safe_float(None, default=99.0) == 99.0

    def test_default_para_invalid(self):
        assert helpers._safe_float("xyz", default=42.0) == 42.0


# ── _safe_int ──────────────────────────────────────────────────────
class TestSafeInt:
    def test_none_retorna_default(self):
        assert helpers._safe_int(None) == 0

    def test_string_vazia_retorna_default(self):
        assert helpers._safe_int("") == 0

    def test_string_nao_numerica(self):
        assert helpers._safe_int("abc") == 0

    def test_string_decimal_invalida(self):
        # int("123.45") levanta ValueError → cai no default
        assert helpers._safe_int("123.45") == 0

    def test_string_numerica(self):
        assert helpers._safe_int("42") == 42

    def test_negativo(self):
        assert helpers._safe_int("-10") == -10

    def test_default_customizado(self):
        assert helpers._safe_int(None, default=99) == 99

    def test_none_value_com_default_none(self):
        # _safe_int(None, default=None) — comportamento atual: cai no except
        # já que int(None or None) levanta TypeError
        assert helpers._safe_int(None, default=None) is None


# ── _clip_str ──────────────────────────────────────────────────────
class TestClipStr:
    def test_none_retorna_string_vazia(self):
        assert helpers._clip_str(None) == ""

    def test_string_vazia(self):
        assert helpers._clip_str("") == ""

    def test_strip_aplicado(self):
        assert helpers._clip_str("  hello  ") == "hello"

    def test_truncamento_padrao(self):
        long_str = "x" * 600
        result = helpers._clip_str(long_str)
        assert len(result) == helpers.MAX_STR_LEN

    def test_exatamente_max_len(self):
        s = "a" * helpers.MAX_STR_LEN
        assert helpers._clip_str(s) == s
        assert len(helpers._clip_str(s)) == helpers.MAX_STR_LEN

    def test_truncamento_customizado(self):
        assert helpers._clip_str("abcdefgh", max_len=4) == "abcd"

    def test_unicode_preservado(self):
        # Caracteres acentuados não devem ser cortados no meio
        assert helpers._clip_str("ação") == "ação"

    def test_inteiro_convertido_em_str(self):
        assert helpers._clip_str(123) == "123"


# ── _data_br (ISO -> dd/mm/aaaa) ───────────────────────────────────
class TestDataBr:
    def test_iso_data_simples(self):
        from helpers import _data_br
        assert _data_br("2026-06-10") == "10/06/2026"

    def test_iso_com_hora(self):
        from helpers import _data_br
        assert _data_br("2026-06-10T14:30:00") == "10/06/2026"

    def test_vazio_preservado(self):
        from helpers import _data_br
        assert _data_br("") == ""
        assert _data_br(None) is None

    def test_formato_desconhecido_preservado(self):
        from helpers import _data_br
        assert _data_br("10/06/2026") == "10/06/2026"
        assert _data_br("sem data") == "sem data"
