"""Regressão — _csv_safe (pentest SEC-13) sem corromper números."""
from helpers import _csv_safe


class TestCsvSafe:
    def test_formula_neutralizada(self):
        assert _csv_safe("=SUM(A1)").startswith("'")
        assert _csv_safe("@cmd").startswith("'")
        assert _csv_safe("-1+1").startswith("'")  # começa com '-' mas NÃO é número
        assert _csv_safe("\t=x").startswith("'")

    def test_numero_preservado(self):
        assert _csv_safe("-150.00") == "-150.00"   # negativo legítimo intacto
        assert _csv_safe("+3") == "+3"
        assert _csv_safe("150") == "150"
        assert _csv_safe("0") == "0"

    def test_texto_e_vazio(self):
        assert _csv_safe("Tinta Branca") == "Tinta Branca"
        assert _csv_safe("") == ""
        assert _csv_safe(None) == ""
