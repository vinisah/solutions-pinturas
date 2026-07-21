"""Exceções customizadas para Solutions Pinturas.
Permite tratamento granular de erros de domínio versus erros de sistema.
"""


class DomainError(Exception):
    """Base de erros de regra de negócio.
    Captura ampla → 400/422 no Flask; mensagem é segura para exibir ao usuário.
    """
    pass


class NotFoundError(DomainError):
    """Recurso não encontrado por ID. Captura → 404."""
    pass


class ValidationError(DomainError, ValueError):
    """Entrada do usuário inválida. Captura → 400.
    Herda ValueError para compat com código legado `except ValueError`.
    """
    pass


class FerramentaNotFoundError(NotFoundError):
    def __init__(self, ferramenta_id):
        super().__init__(f"Ferramenta id={ferramenta_id} não encontrada.")
        self.ferramenta_id = ferramenta_id


class StatusInvalidoError(ValidationError):
    """Valor de status fora do enum permitido."""
    def __init__(self, campo, valor, validos):
        super().__init__(
            f"Status inválido para {campo}: '{valor}'. "
            f"Valores válidos: {', '.join(sorted(validos))}."
        )
        self.campo = campo
        self.valor = valor


class CampoObrigatorioError(ValidationError):
    """Campo obrigatório ausente ou vazio."""
    def __init__(self, campo):
        super().__init__(f"Campo obrigatório ausente: '{campo}'.")
        self.campo = campo
