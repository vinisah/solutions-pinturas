"""Editar Lote — incluir ferramentas esquecidas e corrigir (remover) engano.

A correção NÃO é devolução: a ferramenta volta pra origem/Disponível e a
movimentação vira 'Corrigida', fora do histórico/estatísticas — resolve a
bagunça de "devolver no mesmo minuto da saída". Corrigir é só admin.
"""
import secrets
import pytest
import database as db
from exceptions import ValidationError
from tests.forms import post_form


def _fer(conn, n=1, status="Disponível", local="Depósito"):
    return conn.execute(
        "INSERT INTO ferramentas (tipo,numero_tipo,status,local) VALUES ('EditTest',?,?,?)",
        (n, status, local)).lastrowid


def _seed_lote(conn, fids, destino="Obra X"):
    """Cria uma saída (lote) com as ferramentas. Retorna (lote_id, {fid: mov_id})."""
    lote = secrets.token_hex(8)
    responsavel_id = conn.execute("INSERT INTO funcionarios (nome,funcao,status) VALUES ('Responsável do lote','Operador','Ativo')").lastrowid
    mp = {}
    for fid in fids:
        loc = conn.execute("SELECT local FROM ferramentas WHERE id=?", (fid,)).fetchone()["local"]
        mp[fid] = db.insert_movimentacao(conn, {"ferramenta_id": fid, "destino": destino,
                  "data": "2026-07-18", "responsavel_id": responsavel_id, "lote_id": lote, "origem": loc}, commit=False)
    conn.commit()
    return lote, mp


# ── Adicionar ──────────────────────────────────────────────────────
class TestAdicionar:
    def test_adiciona_ao_lote(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        lote, _ = _seed_lote(conn_clean, [f1])
        assert db.editar_lote(conn_clean, lote, adicionar=[str(f2)], justificativa='Conferencia do lote no teste') == (1, 0)
        r = conn_clean.execute("SELECT status, local FROM ferramentas WHERE id=?", (f2,)).fetchone()
        assert r["status"] == "Em Uso" and r["local"] == "Obra X"
        assert db.get_lote(conn_clean, lote)["em_campo"] == 2

    def test_adicionar_indisponivel_faz_rollback(self, conn_clean):
        f1 = _fer(conn_clean, 1)
        f2 = _fer(conn_clean, 2, status="Manutenção")     # indisponível
        conn_clean.commit()
        lote, _ = _seed_lote(conn_clean, [f1])
        with pytest.raises(ValidationError):
            db.editar_lote(conn_clean, lote, adicionar=[str(f2)], justificativa='Conferencia do lote no teste')
        # atômico: nada entrou
        assert db.get_lote(conn_clean, lote)["em_campo"] == 1

    def test_adicionar_dedup(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        lote, _ = _seed_lote(conn_clean, [f1])
        # mesma ferramenta repetida no form → 1 só
        assert db.editar_lote(conn_clean, lote, adicionar=[str(f2), str(f2)], justificativa='Conferencia do lote no teste') == (1, 0)


# ── Corrigir (remover engano) ──────────────────────────────────────
class TestCorrigir:
    def test_corrige_devolve_e_marca_corrigida(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1, f2])
        assert db.editar_lote(conn_clean, lote, corrigir=[mids[f2]], justificativa='Conferencia do lote no teste') == (0, 1)
        # f2 voltou pra Disponível no local de origem
        r = conn_clean.execute("SELECT status, local FROM ferramentas WHERE id=?", (f2,)).fetchone()
        assert r["status"] == "Disponível" and r["local"] == "Depósito"
        # movimentação = Corrigida (NÃO Concluída — não é ciclo de uso)
        s = conn_clean.execute("SELECT status FROM movimentacoes WHERE id=?", (mids[f2],)).fetchone()["status"]
        assert s == "Corrigida"
        # f1 segue em campo
        assert db.get_lote(conn_clean, lote)["em_campo"] == 1

    def test_corrigida_fora_do_historico_da_ferramenta(self, conn_clean):
        f1 = _fer(conn_clean, 1)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1])
        db.editar_lote(conn_clean, lote, corrigir=[mids[f1]], justificativa='Conferencia do lote no teste')
        # a saída corrigida não polui o histórico de localização (a dor original)
        assert db.get_ferramenta_historico(conn_clean, f1) == []

    def test_corrigida_fora_do_total_da_analise(self, conn_clean):
        fmid = conn_clean.execute("INSERT INTO funcionarios (nome,funcao,status)"
                                  " VALUES ('Ze Teste','Pintor','Ativo')").lastrowid
        f1 = _fer(conn_clean, 1)
        conn_clean.commit()
        lote = secrets.token_hex(8)
        mid = db.insert_movimentacao(conn_clean, {"ferramenta_id": f1, "destino": "Obra",
              "responsavel_id": fmid, "data": "2026-07-18", "lote_id": lote, "origem": "Depósito"})
        conn_clean.commit()
        antes = next(a for a in db.get_analise(conn_clean) if a["funcionario"]["id"] == fmid)["total"]
        db.editar_lote(conn_clean, lote, corrigir=[mid], justificativa='Conferencia do lote no teste')
        depois = next(a for a in db.get_analise(conn_clean) if a["funcionario"]["id"] == fmid)["total"]
        assert antes == 1 and depois == 0

    def test_nao_corrige_item_ja_devolvido(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1, f2])
        db.devolver_lote(conn_clean, lote, [mids[f1]])   # f1 devolvida (Concluída)
        # Um formulário desatualizado deve exigir conferência explícita.
        with pytest.raises(ValidationError, match='já foi devolvida'):
            db.editar_lote(conn_clean, lote, corrigir=[mids[f1]], justificativa='Conferencia do lote no teste')
        s = conn_clean.execute("SELECT status FROM movimentacoes WHERE id=?", (mids[f1],)).fetchone()["status"]
        assert s == "Concluída"   # continua devolvida, não virou Corrigida

    def test_lote_concluido_recusa_edicao(self, conn_clean):
        f1 = _fer(conn_clean, 1)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1])
        db.devolver_lote(conn_clean, lote, [mids[f1]])   # lote 100% concluído
        with pytest.raises(ValidationError):
            db.editar_lote(conn_clean, lote, adicionar=[], justificativa='Conferencia do lote no teste')


# ── Permissão via rota (adicionar=todos; corrigir=só admin) ────────
class TestRotaPermissao:
    def _seed_via_conn(self, fids_n=2, responsavel_id=None):
        conn = db.get_conn()
        if responsavel_id is None:
            responsavel_id = conn.execute("INSERT INTO funcionarios (nome,funcao,status) VALUES ('Responsável HTTP','Operador','Ativo')").lastrowid
        fers = [_fer(conn, i + 1) for i in range(fids_n)]
        conn.commit()
        import secrets as _s
        lote = _s.token_hex(8)
        mids = {}
        for fid in fers:
            loc = conn.execute("SELECT local FROM ferramentas WHERE id=?", (fid,)).fetchone()["local"]
            mids[fid] = db.insert_movimentacao(conn, {"ferramenta_id": fid, "destino": "Obra X",
                        "responsavel_id": responsavel_id, "data": "2026-07-18",
                        "lote_id": lote, "origem": loc}, commit=False)
        conn.commit()
        conn.close()
        return lote, fers, mids

    def test_admin_corrige_pela_rota(self, client):
        lote, fers, mids = self._seed_via_conn()
        with client.session_transaction() as s:
            csrf = s["csrf_token"]
        r = post_form(client, f"/movimentacoes/editar/{lote}",
                        data={"csrf_token": csrf, "justificativa": "Conferência dos itens", "corrigir": str(mids[fers[1]])})
        assert r.status_code == 302
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (mids[fers[1]],)).fetchone()["status"]
        conn.close()
        assert st == "Corrigida"

    def test_nao_admin_NAO_corrige(self, client_user):
        tc, _csrf, fid = client_user
        # lote do PRÓPRIO usuário (passa a trava de posse) — assim o que bloqueia
        # a correção é o gate de admin, não a posse.
        lote, fers, mids = self._seed_via_conn(responsavel_id=fid)
        with tc.session_transaction() as s:
            csrf = s["csrf_token"]
        r = post_form(tc, f"/movimentacoes/editar/{lote}",
                    data={"csrf_token": csrf, "justificativa": "Conferência dos itens", "corrigir": str(mids[fers[1]])})
        assert r.status_code == 200
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM movimentacoes WHERE id=?", (mids[fers[1]],)).fetchone()["status"]
        conn.close()
        assert st == "Ativa"        # bloqueado — só admin corrige

    def test_nao_admin_PODE_adicionar_no_proprio(self, client_user):
        tc, _csrf, fid = client_user
        conn = db.get_conn()
        f_extra = _fer(conn, 9)
        conn.commit(); conn.close()
        # lote do próprio usuário → pode adicionar
        lote, fers, mids = self._seed_via_conn(fids_n=1, responsavel_id=fid)
        with tc.session_transaction() as s:
            csrf = s["csrf_token"]
        r = post_form(tc, f"/movimentacoes/editar/{lote}",
                    data={"csrf_token": csrf, "justificativa": "Conferência dos itens", "adicionar_ids": str(f_extra)})
        assert r.status_code == 302
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM ferramentas WHERE id=?", (f_extra,)).fetchone()["status"]
        conn.close()
        assert st == "Em Uso"       # adicionou (é o próprio lote dele)

    def test_get_editar_renderiza(self, client):
        lote, _fers, _mids = self._seed_via_conn(1)
        r = client.get(f"/movimentacoes/editar/{lote}")
        assert r.status_code == 200
        assert b"Editar Lote" in r.data


# ── Regressões da revisão adversarial ──────────────────────────────
class TestCorrigidaSome:
    def test_item_corrigido_some_do_lote(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1, f2])
        db.editar_lote(conn_clean, lote, corrigir=[mids[f2]], justificativa='Conferencia do lote no teste')
        lt = db.get_lote(conn_clean, lote)
        descs = [i["ferramenta_desc"] for i in lt["itens"]]
        assert "EditTest 2" not in descs          # sumiu (não fica "corrigida")
        assert lt["total"] == 1 and lt["em_campo"] == 1

    def test_lote_todo_corrigido_desaparece_da_lista(self, conn_clean):
        f1 = _fer(conn_clean, 1)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1])
        db.editar_lote(conn_clean, lote, corrigir=[mids[f1]], justificativa='Conferencia do lote no teste')
        assert not any(l["lote_id"] == lote for l in db.get_lotes(conn_clean))


class TestDocumentoSincronizado:
    def test_adicao_e_correcao_atualizam_comprovante(self, conn_clean):
        f1, f2, f3 = (_fer(conn_clean, 1), _fer(conn_clean, 2),
                      _fer(conn_clean, 3))
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1, f2])
        db.create_documento_retirada(conn_clean, [mids[f1], mids[f2]], "admin")

        db.editar_lote(conn_clean, lote, adicionar=[str(f3)],
                       corrigir=[mids[f2]], justificativa='Conferencia do lote no teste')

        doc = db.get_documento_retirada(conn_clean, mids[f1])
        labels = [item["label"] for item in doc["itens"]]
        movimentos_atuais = conn_clean.execute(
            "SELECT id FROM movimentacoes WHERE lote_id=? AND status!='Corrigida' "
            "ORDER BY id", (lote,)
        ).fetchall()
        assert labels == ["EditTest 1", "EditTest 3"]
        assert doc["mov_ids"] == [row["id"] for row in movimentos_atuais]
        assert db.get_documento_retirada(conn_clean, mids[f2])['id'] == doc['id']
        anterior = db.get_documento_retirada(conn_clean, mids[f2], revisao=1)
        assert [item['label'] for item in anterior['itens']] == ['EditTest 1', 'EditTest 2']
        assert anterior['versao_historica']

    def test_correcao_total_preserva_comprovante_anulado(self, conn_clean):
        f1 = _fer(conn_clean, 1)
        conn_clean.commit()
        lote, mids = _seed_lote(conn_clean, [f1])
        db.create_documento_retirada(conn_clean, mids[f1], "admin")

        db.editar_lote(conn_clean, lote, corrigir=[mids[f1]], justificativa='Conferencia do lote no teste')

        doc = db.get_documento_retirada(conn_clean, mids[f1])
        assert doc['situacao'] == 'Anulado'
        assert doc['versao'] == 2
        assert len(doc['historico']) == 2
        assert conn_clean.execute(
            "SELECT COUNT(*) FROM documentos_retirada"
        ).fetchone()[0] == 1


class TestRobustez:
    def test_add_nao_numerico_nao_da_500(self, client):
        conn = db.get_conn(); f1 = _fer(conn, 1); conn.commit()
        lote, _ = _seed_lote(conn, [f1]); conn.close()
        with client.session_transaction() as s:
            csrf = s["csrf_token"]
        r = post_form(client, f"/movimentacoes/editar/{lote}",
                        data={"csrf_token": csrf, "justificativa": "Conferência dos itens", "adicionar_ids": "abc"})
        assert r.status_code != 500        # id adulterado não derruba com 500

    def test_add_em_avulso_legado_recusa(self, conn_clean):
        f1, f2 = _fer(conn_clean, 1), _fer(conn_clean, 2)
        conn_clean.commit()
        mid = db.insert_movimentacao(conn_clean, {"ferramenta_id": f1, "destino": "Obra",
              "data": "2026-07-18", "origem": "Depósito"})   # avulsa, sem lote_id
        conn_clean.commit()
        with pytest.raises(ValidationError):
            db.editar_lote(conn_clean, f"single-{mid}", adicionar=[str(f2)], justificativa='Conferencia do lote no teste')
        # mas corrigir a avulsa funciona
        assert db.editar_lote(conn_clean, f"single-{mid}", corrigir=[mid], justificativa='Conferencia do lote no teste') == (0, 1)

    def test_nao_priv_nao_edita_lote_de_outro(self, client_user):
        tc, _csrf, fid = client_user
        conn = db.get_conn()
        f1, f2 = _fer(conn, 1), _fer(conn, 2)
        outro = conn.execute("INSERT INTO funcionarios (nome,funcao,status)"
                             " VALUES ('Outro Func','Pintor','Ativo')").lastrowid
        conn.commit()
        lote = secrets.token_hex(8)
        db.insert_movimentacao(conn, {"ferramenta_id": f1, "destino": "Obra",
            "responsavel_id": outro, "data": "2026-07-18", "lote_id": lote, "origem": "Depósito"})
        conn.commit(); conn.close()
        with tc.session_transaction() as s:
            csrf = s["csrf_token"]
        r = post_form(tc, f"/movimentacoes/editar/{lote}",
                    data={"csrf_token": csrf, "justificativa": "Conferência dos itens", "adicionar_ids": str(f2)})
        assert r.status_code == 302
        conn = db.get_conn()
        st = conn.execute("SELECT status FROM ferramentas WHERE id=?", (f2,)).fetchone()["status"]
        conn.close()
        assert st == "Disponível"          # bloqueado: não editou lote de outro
