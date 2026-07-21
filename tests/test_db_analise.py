"""Testes para get_analise (score formula)."""
import pytest
import database as db


def _seed_funcionario(conn, nome="Test Func"):
    cur = conn.execute(
        "INSERT INTO funcionarios (nome, funcao, telefone, email, status, data_admissao, observacoes)"
        " VALUES (?,?,?,?,?,?,?)",
        (nome, "Pintor", "1234", "", "Ativo", "2024-01-01", "")
    )
    conn.commit()
    return cur.lastrowid


def _seed_movimentacao(conn, responsavel_id, status="Ativa"):
    conn.execute(
        "INSERT INTO movimentacoes (ferramenta_id, ferramenta_desc, origem, destino, "
        "responsavel_id, responsavel_nome, data, data_retorno, motivo, status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (None, "T", "Dep", "Obra", responsavel_id, "X", "2026-01-01", "", "", status)
    )
    conn.commit()


class TestGetAnalise:
    def test_funcionario_sem_movs_score_100(self, conn_clean):
        fid = _seed_funcionario(conn_clean, "F Sem Movs")
        result = db.get_analise(conn_clean)
        meu = next(r for r in result if r["funcionario"]["id"] == fid)
        assert meu["total"]  == 0
        assert meu["ativas"] == 0
        assert meu["score"]  == 100

    def test_funcionario_5_ativas_score_75(self, conn_clean):
        fid = _seed_funcionario(conn_clean, "F 5 Ativas")
        for _ in range(5):
            _seed_movimentacao(conn_clean, fid, "Ativa")
        result = db.get_analise(conn_clean)
        meu = next(r for r in result if r["funcionario"]["id"] == fid)
        assert meu["total"]  == 5
        assert meu["ativas"] == 5
        # Formula: 100 - 5*5 = 75
        assert meu["score"] == 75

    def test_score_clamp_zero(self, conn_clean):
        fid = _seed_funcionario(conn_clean, "F 30 Ativas")
        for _ in range(30):
            _seed_movimentacao(conn_clean, fid, "Ativa")
        result = db.get_analise(conn_clean)
        meu = next(r for r in result if r["funcionario"]["id"] == fid)
        # 100 - 30*5 = -50 → clamp para 0
        assert meu["score"] == 0

    def test_concluidas_nao_penalizam_score(self, conn_clean):
        fid = _seed_funcionario(conn_clean, "F Concluidas")
        for _ in range(10):
            _seed_movimentacao(conn_clean, fid, "Concluída")
        result = db.get_analise(conn_clean)
        meu = next(r for r in result if r["funcionario"]["id"] == fid)
        assert meu["total"]      == 10
        assert meu["ativas"]     == 0
        assert meu["concluidas"] == 10
        # Score = 100 - 0*5 = 100
        assert meu["score"] == 100

    def test_ordenacao_por_score_desc(self, conn_clean):
        f1 = _seed_funcionario(conn_clean, "Top")          # 0 ativas → 100
        f2 = _seed_funcionario(conn_clean, "Meio")         # 5 ativas → 75
        f3 = _seed_funcionario(conn_clean, "Pior")         # 10 ativas → 50
        for _ in range(5):  _seed_movimentacao(conn_clean, f2, "Ativa")
        for _ in range(10): _seed_movimentacao(conn_clean, f3, "Ativa")
        result = db.get_analise(conn_clean)
        scores = [r["score"] for r in result]
        # Verifica ordem decrescente
        assert scores == sorted(scores, reverse=True)
