"""Testes para hierarquia de exceções em exceptions.py."""
import pytest
from exceptions import (
    DomainError, NotFoundError, ValidationError,
    FerramentaNotFoundError, StatusInvalidoError,
    CampoObrigatorioError,
)


class TestHerarquia:
    def test_validation_error_eh_value_error(self):
        # Retrocompat: código legado usa `except ValueError`
        assert issubclass(ValidationError, ValueError)

    def test_validation_error_eh_domain_error(self):
        assert issubclass(ValidationError, DomainError)

    def test_not_found_error_eh_domain_error(self):
        assert issubclass(NotFoundError, DomainError)

    def test_ferramenta_not_found_eh_not_found(self):
        assert issubclass(FerramentaNotFoundError, NotFoundError)

    def test_status_invalido_eh_validation(self):
        assert issubclass(StatusInvalidoError, ValidationError)

    def test_campo_obrigatorio_eh_validation(self):
        assert issubclass(CampoObrigatorioError, ValidationError)


class TestFerramentaNotFound:
    def test_armazena_id(self):
        e = FerramentaNotFoundError(42)
        assert e.ferramenta_id == 42

    def test_mensagem_inclui_id(self):
        e = FerramentaNotFoundError(99)
        assert "99" in str(e)
        assert "não encontrada" in str(e).lower()


class TestStatusInvalido:
    def test_armazena_campo_e_valor(self):
        validos = {"A", "B", "C"}
        e = StatusInvalidoError("status_item", "X", validos)
        assert e.campo == "status_item"
        assert e.valor == "X"

    def test_mensagem_lista_validos(self):
        validos = {"Atendido", "Falta"}
        e = StatusInvalidoError("status_item", "Xpto", validos)
        msg = str(e)
        assert "Atendido" in msg
        assert "Falta" in msg
        assert "Xpto" in msg

    def test_set_vazio_de_validos(self):
        # Caso degenerado mas não deve quebrar
        e = StatusInvalidoError("s", "x", set())
        assert "x" in str(e)


class TestCampoObrigatorio:
    def test_armazena_campo(self):
        e = CampoObrigatorioError("nome")
        assert e.campo == "nome"

    def test_mensagem_inclui_campo(self):
        e = CampoObrigatorioError("solicitante")
        assert "solicitante" in str(e)

    def test_pode_ser_capturado_como_value_error(self):
        # Verifica retrocompat
        with pytest.raises(ValueError):
            raise CampoObrigatorioError("teste")
