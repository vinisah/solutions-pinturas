"""Testes para insert_ferramenta, update_ferramenta, _resolve_responsavel."""
import pytest
import database as db
from exceptions import (
    ValidationError, CampoObrigatorioError, FerramentaNotFoundError,
)


def _seed_categoria(conn, nome="Lixadeira"):
    db.insert_categoria_ferramenta(conn, nome)
    return nome


def _seed_funcionario(conn, nome="João Teste"):
    cur = conn.execute(
        "INSERT INTO funcionarios (nome, funcao, telefone, email, status, data_admissao, observacoes)"
        " VALUES (?,?,?,?,?,?,?)",
        (nome, "Pintor", "1234", "", "Ativo", "2024-01-01", "")
    )
    conn.commit()
    return cur.lastrowid


# ── _resolve_responsavel ───────────────────────────────────────────
class TestResolveResponsavel:
    def test_raw_id_vazio_retorna_none(self, conn):
        rid, nome = db._resolve_responsavel(conn, "")
        assert rid is None
        assert nome == ""

    def test_raw_id_none_retorna_none(self, conn):
        rid, nome = db._resolve_responsavel(conn, None)
        assert rid is None
        assert nome == ""

    def test_raw_id_nao_numerico_levanta(self, conn):
        with pytest.raises(ValidationError):
            db._resolve_responsavel(conn, "abc")

    def test_raw_id_valido_retorna_tupla(self, conn):
        fid = _seed_funcionario(conn, "Pedro Teste")
        rid, nome = db._resolve_responsavel(conn, str(fid))
        assert rid  == fid
        assert nome == "Pedro Teste"

    def test_raw_id_existente_mas_funcionario_apagado(self, conn):
        # ID numérico válido mas funcionário inexistente → retorna nome vazio
        rid, nome = db._resolve_responsavel(conn, "999999")
        assert rid  == 999999
        assert nome == ""


# ── insert_ferramenta ──────────────────────────────────────────────
class TestInsertFerramenta:
    def test_tipo_vazio_levanta(self, conn):
        with pytest.raises(CampoObrigatorioError):
            db.insert_ferramenta(conn, {"tipo": "", "status": "Disponível"})

    def test_tipo_none_levanta(self, conn):
        with pytest.raises(CampoObrigatorioError):
            db.insert_ferramenta(conn, {"status": "Disponível"})

    def test_tipo_nao_cadastrado_levanta(self, conn):
        with pytest.raises(ValidationError):
            db.insert_ferramenta(conn, {"tipo": "TipoInexistente_XYZ", "status": "Disponível"})

    def test_tipo_inexistente_nao_eh_campo_obrigatorio(self, conn):
        # Quer garantir que o raise é ValidationError genérico, não CampoObrigatorioError
        with pytest.raises(ValidationError) as exc_info:
            db.insert_ferramenta(conn, {"tipo": "XYZ_NAO_EXISTE", "status": "Disponível"})
        assert not isinstance(exc_info.value, CampoObrigatorioError)

    def test_status_invalido_cai_para_disponivel(self, conn):
        cat = _seed_categoria(conn, "TestCatX")
        db.insert_ferramenta(conn, {"tipo": cat, "status": "STATUS_BIZARRO"})
        row = conn.execute("SELECT status FROM ferramentas WHERE tipo=?", (cat,)).fetchone()
        assert row["status"] == "Disponível"

    def test_insert_valido_persiste(self, conn):
        cat = _seed_categoria(conn, "TestCatPersist")
        db.insert_ferramenta(conn, {
            "tipo": cat, "status": "Disponível",
            "local": "Depósito", "marca": "Bosch",
        })
        row = conn.execute("SELECT * FROM ferramentas WHERE tipo=?", (cat,)).fetchone()
        assert row is not None
        assert row["status"] == "Disponível"
        assert row["marca"]  == "Bosch"

    def test_numero_tipo_auto_incremento(self, conn):
        cat = _seed_categoria(conn, "TestCatAuto")
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        rows = conn.execute("SELECT numero_tipo FROM ferramentas WHERE tipo=? ORDER BY id", (cat,)).fetchall()
        numeros = [r["numero_tipo"] for r in rows]
        assert numeros[0] != numeros[1]  # IDs únicos por tipo


# ── update_ferramenta ──────────────────────────────────────────────
class TestUpdateFerramenta:
    def test_disponivel_zera_responsavel(self, conn):
        cat = _seed_categoria(conn, "TestCatUp")
        fid = _seed_funcionario(conn, "Carlos Teste")
        # Cria ferramenta com responsável e status "Em Uso"
        db.insert_ferramenta(conn, {
            "tipo": cat, "status": "Em Uso",
            "responsavel_id": str(fid), "local": "Obra X",
        })
        ferramenta_id = conn.execute(
            "SELECT id FROM ferramentas WHERE tipo=?", (cat,)
        ).fetchone()["id"]

        # Atualiza para Disponível → deve zerar responsável
        db.update_ferramenta(conn, ferramenta_id, {
            "status": "Disponível", "local": "Depósito",
            "responsavel_id": str(fid),  # deve ser ignorado
            "marca": "Bosch",
        })
        row = conn.execute("SELECT * FROM ferramentas WHERE id=?", (ferramenta_id,)).fetchone()
        assert row["status"] == "Disponível"
        assert row["responsavel_id"]  is None
        assert row["responsavel_nome"] == ""

    def test_em_uso_preserva_responsavel(self, conn):
        cat = _seed_categoria(conn, "TestCatEmUso")
        fid = _seed_funcionario(conn, "Ana Teste")
        db.insert_ferramenta(conn, {"tipo": cat, "status": "Disponível"})
        ferramenta_id = conn.execute(
            "SELECT id FROM ferramentas WHERE tipo=?", (cat,)
        ).fetchone()["id"]

        db.update_ferramenta(conn, ferramenta_id, {
            "status": "Em Uso", "responsavel_id": str(fid),
            "local": "Obra Y", "marca": "",
        })
        row = conn.execute("SELECT * FROM ferramentas WHERE id=?", (ferramenta_id,)).fetchone()
        assert row["status"]         == "Em Uso"
        assert row["responsavel_id"] == fid
        assert row["local"]          == "Obra Y"
