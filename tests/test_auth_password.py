"""Testes para check_strong_password em auth.py."""
import pytest
import auth


class TestPasswordRejected:
    def test_none_rejeitado(self):
        ok, msg = auth.check_strong_password(None)
        assert ok is False
        assert "invalid" in msg.lower() or "valida" in msg.lower()

    def test_inteiro_rejeitado(self):
        ok, msg = auth.check_strong_password(123456)
        assert ok is False

    def test_vazio_rejeitado(self):
        ok, _ = auth.check_strong_password("")
        assert ok is False

    def test_menos_de_10_chars(self):
        ok, msg = auth.check_strong_password("Abc1@9!")
        assert ok is False
        assert "10" in msg

    def test_mais_de_200_chars(self):
        senha = "Aa1!" + "x" * 200
        ok, msg = auth.check_strong_password(senha)
        assert ok is False
        assert "200" in msg

    def test_senha_comum_blocklist(self):
        ok, msg = auth.check_strong_password("12345678")
        assert ok is False

    def test_senha_comum_password(self):
        # "password" tem 8 chars — vai falhar no length antes do blocklist
        ok, _ = auth.check_strong_password("password")
        assert ok is False

    def test_senha_comum_senha123(self):
        # 8 chars — falha no length antes do blocklist
        ok, _ = auth.check_strong_password("senha123")
        assert ok is False

    def test_sem_minuscula(self):
        ok, msg = auth.check_strong_password("ABCDEF1234")
        assert ok is False
        assert "minuscula" in msg.lower() or "minúscula" in msg.lower()

    def test_sem_maiuscula(self):
        ok, msg = auth.check_strong_password("abcdef1234")
        assert ok is False
        assert "maiuscula" in msg.lower() or "maiúscula" in msg.lower()

    def test_sem_digito(self):
        ok, msg = auth.check_strong_password("AbcdefGhij")
        assert ok is False
        assert "numero" in msg.lower() or "número" in msg.lower()

    def test_sequencia_numerica(self):
        ok, msg = auth.check_strong_password("Abcd12345f")
        assert ok is False
        assert "sequencia" in msg.lower() or "sequência" in msg.lower()

    def test_sequencia_alfabetica(self):
        ok, msg = auth.check_strong_password("Xabcdef987")
        assert ok is False

    def test_sequencia_qwerty(self):
        ok, _ = auth.check_strong_password("Xqwer98765")
        assert ok is False

    def test_caracteres_repetidos(self):
        ok, msg = auth.check_strong_password("Aaaaabc123")
        assert ok is False
        assert "repetid" in msg.lower()


class TestPasswordAccepted:
    def test_senha_forte_basica(self):
        ok, msg = auth.check_strong_password("Senha@2026!")
        assert ok is True
        assert msg == ""

    def test_senha_com_simbolos(self):
        ok, _ = auth.check_strong_password("MinhaS3#nh@Forte")
        assert ok is True

    def test_senha_longa_valida(self):
        # 50 chars, sem sequência, sem repetição
        ok, _ = auth.check_strong_password("Pa55phrase!ComMaisPalavrasSemSeq#Final")
        assert ok is True

    def test_exatamente_10_chars(self):
        ok, _ = auth.check_strong_password("Pntr@2026X")
        assert ok is True
