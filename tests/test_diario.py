"""Testes do Diário de Obras: cadastros (clientes/equipes/setores), fluxo do
diário (rascunho → validação → enviado → aprovado/correção), fotos, WhatsApp,
PDF, pendências e travas de imutabilidade."""
import io

import pytest

import database as db
from exceptions import ValidationError


# ── helpers ─────────────────────────────────────────────────────────
def _obra(conn, nome="Obra Teste", cliente_id=None):
    conn.execute(
        "INSERT INTO obras (nome, cliente, status, cliente_id) VALUES (?,?,?,?)",
        (nome, "Cliente Txt", "Em Andamento", cliente_id))
    conn.commit()
    return conn.execute("SELECT id FROM obras WHERE nome=?", (nome,)).fetchone()[0]


def _func(conn, nome="FUNC TESTE"):
    conn.execute("INSERT INTO funcionarios (nome, funcao, status) VALUES (?,?, 'Ativo')",
                 (nome, "Pintor"))
    conn.commit()
    return conn.execute("SELECT id FROM funcionarios WHERE nome=?", (nome,)).fetchone()[0]


def _diario_completo(conn, obra_id, func_id, com_foto=True):
    """Cria diário que passa em todas as validações de envio."""
    eq_id = db.insert_equipe(conn, {"nome": "Equipe Delta"}, [func_id])
    did = db.create_diario(conn, {
        "obra_id": obra_id, "equipe_id": eq_id, "data": "2026-07-01",
        "dds": "1", "epis": "1", "sem_pendencias": "1",
    }, "Tester")
    db.replace_diario_filhos(
        conn, did,
        [{"descricao": "Pintura de fachada", "local": "Bloco A"}],
        [{"funcionario_id": func_id, "nome": conn.execute('SELECT nome FROM funcionarios WHERE id=?', (func_id,)).fetchone()[0], "funcao": "Pintor"}],
        [{"material": "Tinta acrílica", "cor": "Branco"}],
        [])
    if com_foto:
        db.add_diario_foto(conn, did, "x.jpg", "Serviço executado", "teste", "tester")
    return did


# ── cadastros ───────────────────────────────────────────────────────
class TestCadastros:
    def test_cliente_crud(self, conn):
        cid = db.insert_cliente(conn, {"nome": "ALIBRA", "telefone": "45 9999"})
        assert db.get_cliente(conn, cid)["nome"] == "ALIBRA"
        db.update_cliente(conn, cid, {"nome": "ALIBRA SA", "ativo": "1"})
        assert db.get_cliente(conn, cid)["nome"] == "ALIBRA SA"
        db.delete_cliente(conn, cid)
        assert db.get_cliente(conn, cid) is None

    def test_cliente_nome_obrigatorio(self, conn):
        with pytest.raises(ValidationError):
            db.insert_cliente(conn, {"nome": "  "})

    def test_cliente_vinculado_a_obra_nao_exclui(self, conn):
        cid = db.insert_cliente(conn, {"nome": "CVale"})
        _obra(conn, "Obra CVale", cliente_id=cid)
        with pytest.raises(ValidationError):
            db.delete_cliente(conn, cid)

    def test_equipe_com_membros(self, conn):
        f1 = _func(conn, "A UM")
        f2 = _func(conn, "B DOIS")
        eid = db.insert_equipe(conn, {"nome": "Delta", "encarregado_id": f1}, [f1, f2])
        eq = db.get_equipe(conn, eid)
        assert eq["nome"] == "Delta" and len(eq["membros"]) == 2
        db.update_equipe(conn, eid, {"nome": "Delta", "ativo": "1"}, [f2])
        assert len(db.get_equipe(conn, eid)["membros"]) == 1

    def test_setores(self, conn):
        oid = _obra(conn)
        sid = db.insert_setor(conn, oid, {"nome": "Fachada"})
        assert db.get_setores_obra(conn, oid)[0]["nome"] == "Fachada"
        db.delete_setor(conn, sid)
        assert db.get_setores_obra(conn, oid) == []


# ── fluxo do diário ────────────────────────────────────────────────
class TestDiarioFluxo:
    def test_cria_rascunho_numero_sequencial(self, conn):
        oid = _obra(conn)
        d1 = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        d2 = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-02"}, "T")
        n1 = db.get_diario(conn, d1)["numero"]
        n2 = db.get_diario(conn, d2)["numero"]
        assert n1.startswith("DIA-") and n1 != n2

    def test_envio_bloqueado_sem_obrigatorios(self, conn):
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        faltas = db.validar_envio_diario(conn, did)
        assert any("serviço" in f for f in faltas)
        assert any("foto" in f for f in faltas)
        with pytest.raises(ValidationError):
            db.enviar_diario(conn, did)

    def test_fluxo_enviar_aprovar(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        assert db.validar_envio_diario(conn, did) == []
        db.enviar_diario(conn, did)
        assert db.get_diario(conn, did)["status"] == "Enviado"
        db.aprovar_diario(conn, did, "Admin")
        d = db.get_diario(conn, did)
        assert d["status"] == "Aprovado" and d["aprovado_por"] == "Admin"

    def test_aprovado_e_imutavel(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        db.enviar_diario(conn, did)
        db.aprovar_diario(conn, did, "Admin")
        with pytest.raises(ValidationError):
            db.update_diario(conn, did, {"obra_id": oid, "data": "2026-07-05"})
        with pytest.raises(ValidationError):
            db.replace_diario_filhos(conn, did, [], [], [], [])
        with pytest.raises(ValidationError):
            db.add_diario_foto(conn, did, "y.jpg", "Outros", "", "t")
        with pytest.raises(ValidationError):
            db.delete_diario(conn, did)

    def test_correcao_reabre_edicao(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        db.enviar_diario(conn, did)
        db.pedir_correcao_diario(conn, did, "Admin", "faltou foto do isolamento")
        d = db.get_diario(conn, did)
        assert d["status"] == "Correção" and "isolamento" in d["obs_revisao"]
        db.update_diario(conn, did, {"obra_id": oid, "data": "2026-07-01",
                                     "dds": "1", "epis": "1", "sem_pendencias": "1"})

    def test_duplicar_sem_fotos_e_pendencias(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        db.replace_diario_filhos(
            conn, did,
            [{"descricao": "Lixamento"}],
            [{"funcionario_id": fid, "nome": "FUNC TESTE"}],
            [],
            [{"tipo": "Chuva", "descricao": "chuva à tarde"}])
        novo = db.duplicar_diario(conn, did, "T2")
        d2 = db.get_diario(conn, novo)
        assert d2["status"] == "Rascunho"
        assert len(d2["servicos"]) == 1
        assert d2["fotos"] == [] and d2["pendencias"] == []

    def test_enviar_exige_pendencia_ou_sem_pendencias(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        eq = db.insert_equipe(conn, {"nome": "EqX"}, [fid])
        did = db.create_diario(conn, {"obra_id": oid, "equipe_id": eq,
                                      "data": "2026-07-01", "dds": "1", "epis": "1"}, "T")
        db.replace_diario_filhos(conn, did, [{"descricao": "Pintura"}],
                                 [{"nome": "Alguém"}], [], [])
        db.add_diario_foto(conn, did, "z.jpg", "Outros", "", "t")
        faltas = db.validar_envio_diario(conn, did)
        assert any("endências" in f for f in faltas)
        # registra pendência → passa
        db.replace_diario_filhos(conn, did, [{"descricao": "Pintura"}],
                                 [{"nome": "Alguém"}], [],
                                 [{"tipo": "Chuva", "descricao": "parou às 14h"}])
        assert db.validar_envio_diario(conn, did) == []

    def test_limite_de_fotos(self, conn):
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        for i in range(8):
            db.add_diario_foto(conn, did, f"f{i}.jpg", "Outros", "", "t")
        with pytest.raises(ValidationError):
            db.add_diario_foto(conn, did, "f9.jpg", "Outros", "", "t")

    def test_whatsapp_text(self, conn):
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        txt = db.diario_whatsapp_text(db.get_diario(conn, did))
        assert "DIÁRIO DE OBRA" in txt
        assert "Pintura de fachada" in txt
        assert "01/07/2026" in txt
        assert "DDS realizado: Sim" in txt
        assert "FUNC TESTE" in txt

    def test_excluir_obra_com_diario_bloqueado(self, conn):
        # Correção A: excluir obra com diário deve ser bloqueado (não orfanizar).
        oid = _obra(conn)
        db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        with pytest.raises(ValidationError):
            db.delete_obra(conn, oid)

    def test_foto_imutavel_em_enviado(self, conn):
        # Correção F: diário Enviado não aceita add/remover foto.
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        db.enviar_diario(conn, did)
        with pytest.raises(ValidationError):
            db.add_diario_foto(conn, did, "nova.jpg", "Outros", "", "t")
        foto_id = db.get_diario(conn, did)["fotos"][0]["id"]
        with pytest.raises(ValidationError):
            db.delete_diario_foto(conn, foto_id)

    def test_ordem_foto_sem_colisao(self, conn):
        # Correção K: excluir foto do meio e adicionar não reusa 'ordem'.
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        ids = [db.add_diario_foto(conn, did, f"f{i}.jpg", "Outros", "", "t") for i in range(3)]
        db.delete_diario_foto(conn, ids[1])          # remove a do meio (ordem 2)
        db.add_diario_foto(conn, did, "f4.jpg", "Outros", "", "t")
        ordens = [f["ordem"] for f in db.get_diario(conn, did)["fotos"]]
        assert len(ordens) == len(set(ordens)), f"ordem repetida: {ordens}"

    def test_excluir_equipe_vinculada_a_obra_bloqueado(self, conn):
        # Correção I: equipe vinculada a obra não pode ser excluída.
        fid = _func(conn)
        eid = db.insert_equipe(conn, {"nome": "EqObra"}, [fid])
        _obra(conn, "Obra Eq")
        conn.execute("UPDATE obras SET equipe_id=? WHERE nome='Obra Eq'", (eid,))
        conn.commit()
        with pytest.raises(ValidationError):
            db.delete_equipe(conn, eid)

    def test_excluir_funcionario_preserva_equipe(self, conn):
        # Excluir não deve apagar silenciosamente a composição da equipe.
        f1 = _func(conn, "ENC UM")
        eid = db.insert_equipe(conn, {"nome": "EqLimpa", "encarregado_id": f1}, [f1])
        with pytest.raises(ValidationError, match='equipe'):
            db.delete_funcionario(conn, f1, "t")
        eq = db.get_equipe(conn, eid)
        assert len(eq["membros"]) == 1 and eq["encarregado_id"] == f1
        # get_equipes: contagem bate com a lista (sem órfão)
        n = next(e["n_membros"] for e in db.get_equipes(conn) if e["id"] == eid)
        assert n == 1

    def test_pdf_com_fotos_reais_impar(self, conn, tmp_path):
        # Regressão: nº ÍMPAR de fotos reais em disco quebrava o PDF (célula
        # de preenchimento [""] não embrulhável pelo reportlab → 500).
        import base64
        from pdf_nf import build_diario_pdf
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
        oid = _obra(conn)
        fid = _func(conn)
        for n in (1, 2, 3):
            did = _diario_completo(conn, oid, fid, com_foto=False)
            fotos = []
            for i in range(n):
                p = tmp_path / f"{did}_{i}.png"
                p.write_bytes(png)
                fotos.append((str(p), f"foto {i}"))
            pdf = build_diario_pdf(db.get_diario(conn, did), fotos)
            assert pdf[:4] == b"%PDF", f"falhou com {n} fotos"

    def test_dds_epis_none_nao_vira_nao(self, conn):
        # Correção #1: rascunho sem DDS/EPIs → "Não informado", nunca "Não".
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        db.replace_diario_filhos(conn, did, [{"descricao": "X"}], [{"nome": "F"}], [], [])
        d = db.get_diario(conn, did)
        assert d["dds"] is None and d["epis"] is None
        txt = db.diario_whatsapp_text(d)
        assert "DDS realizado: Não informado" in txt
        assert "DDS realizado: Não\n" not in txt and "EPIs conferidos: Não\n" not in txt
        from pdf_nf import build_diario_pdf
        assert build_diario_pdf(d, [])[:4] == b"%PDF"

    def test_percentual_texto_nao_quebra_pdf(self, conn):
        # Percentual brasileiro válido e campo opcional vazio não quebram o PDF.
        oid = _obra(conn)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        db.replace_diario_filhos(
            conn, did,
            [{"descricao": "Pintura", "percentual": ""},
             {"descricao": "Massa", "percentual": "50,5"}],
            [{"nome": "F"}], [], [])
        servs = db.get_diario(conn, did)["servicos"]
        assert servs[0]["percentual"] is None          # vazio → None
        assert abs(servs[1]["percentual"] - 50.5) < 0.01  # '50,5' → 50.5
        from pdf_nf import build_diario_pdf
        assert build_diario_pdf(db.get_diario(conn, did), [])[:4] == b"%PDF"

    def test_filtro_cliente_pega_texto_livre(self, conn):
        # Correção #5: filtrar por cliente casa obra vinculada E obra avulsa (texto).
        cid = db.insert_cliente(conn, {"nome": "ACME"})
        o1 = _obra(conn, "Obra FK", cliente_id=cid)     # vinculada
        conn.execute("INSERT INTO obras (nome,cliente,status) VALUES ('Obra Txt','ACME','Em Andamento')")
        conn.commit()
        o2 = conn.execute("SELECT id FROM obras WHERE nome='Obra Txt'").fetchone()[0]
        db.create_diario(conn, {"obra_id": o1, "data": "2026-07-01"}, "T")
        db.create_diario(conn, {"obra_id": o2, "data": "2026-07-02"}, "T")
        achados = db.get_diarios(conn, cliente_id=cid)
        assert len(achados) == 2, "filtro deve pegar obra vinculada + avulsa com mesmo nome"

    def test_update_diario_sem_obra_id_nao_500(self, conn):
        # Correção #6: update sem obra_id → ValidationError (não KeyError/500).
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        with pytest.raises(ValidationError):
            db.update_diario(conn, did, {"data": "2026-07-02"})  # sem obra_id

    def test_pdf_com_e_comercial_no_nome(self, conn):
        # Correção H: nome com '&' não pode quebrar a geração do PDF.
        cid = db.insert_cliente(conn, {"nome": "Silva & Cia < Ltda >"})
        oid = _obra(conn, "Obra E-comercial", cliente_id=cid)
        fid = _func(conn)
        did = _diario_completo(conn, oid, fid)
        from pdf_nf import build_diario_pdf
        pdf = build_diario_pdf(db.get_diario(conn, did), [])
        assert pdf[:4] == b"%PDF"

    def test_pendencias_abertas(self, conn):
        oid = _obra(conn)
        did = db.create_diario(conn, {"obra_id": oid, "data": "2026-07-01"}, "T")
        db.replace_diario_filhos(conn, did, [], [], [],
                                 [{"tipo": "Chuva", "descricao": "aberta X"},
                                  {"tipo": "Outro", "descricao": "resolvida Y",
                                   "status": "Resolvida"}])
        abertas = db.get_pendencias_abertas(conn, obra_id=oid)
        assert len(abertas) == 1 and abertas[0]["descricao"] == "aberta X"


# ── rotas (client Flask) ───────────────────────────────────────────
class TestDiarioRotas:
    def _setup(self, client):
        conn = db.get_conn()
        oid = _obra(conn, "Obra Rota")
        fid = _func(conn, "ROTA FUNC")
        did = _diario_completo(conn, oid, fid, com_foto=False)
        conn.close()
        return oid, fid, did

    def test_lista_diarios(self, client):
        self._setup(client)
        r = client.get("/diarios")
        assert r.status_code == 200
        assert "DIA-".encode() in r.data

    def test_detalhe_e_whatsapp(self, client):
        _, _, did = self._setup(client)
        r = client.get(f"/diarios/{did}")
        assert r.status_code == 200
        assert "WhatsApp".encode() in r.data

    def test_upload_foto_e_enviar(self, client, csrf_token):
        _, _, did = self._setup(client)
        from PIL import Image
        imagem = io.BytesIO()
        Image.new('RGB', (16, 16), 'white').save(imagem, format='JPEG')
        imagem.seek(0)
        data = {
            "csrf_token": csrf_token,
            "categoria": "Serviço executado",
            "legenda": "vista geral",
            "fotos": (imagem, "obra.jpg"),
        }
        from tests.forms import form_data
        data = form_data(client,f"/diarios/{did}",data)
        r = client.post(f"/diarios/{did}/fotos", data=data,
                        content_type="multipart/form-data", follow_redirects=True)
        assert r.status_code == 200
        conn = db.get_conn()
        assert len(db.get_diario(conn, did)["fotos"]) == 1
        conn.close()
        # agora envia
        from tests.forms import post_form
        r = post_form(client, f"/diarios/{did}/enviar",
                        follow_redirects=True)
        assert r.status_code == 200
        conn = db.get_conn()
        assert db.get_diario(conn, did)["status"] == "Enviado"
        conn.close()

    def test_upload_foto_grande_rejeitada(self, client, csrf_token):
        _, _, did = self._setup(client)
        from constants import DIARIO_FOTO_MAX_BYTES
        blob = io.BytesIO(b"x" * (DIARIO_FOTO_MAX_BYTES + 1))
        from tests.forms import form_data
        r = client.post(f"/diarios/{did}/fotos",
                        data=form_data(client,f"/diarios/{did}", {"categoria": "Outros",
                              "legenda": "", "fotos": (blob, "grande.jpg")}),
                        content_type="multipart/form-data", follow_redirects=True)
        assert r.status_code == 200
        conn = db.get_conn()
        assert db.get_diario(conn, did)["fotos"] == []
        conn.close()

    def test_pdf_diario(self, client):
        _, _, did = self._setup(client)
        r = client.get(f"/diarios/{did}/pdf")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"

    def test_clientes_crud_rotas(self, client, csrf_token):
        from tests.forms import post_form
        r = post_form(client, "/clientes/novo",
                        data={"nome": "Sicredi"},
                        follow_redirects=True)
        assert r.status_code == 200 and "Sicredi".encode() in r.data
        conn = db.get_conn()
        assert conn.execute("SELECT 1 FROM clientes WHERE nome='Sicredi'").fetchone()
        conn.close()

    def test_novo_diario_form_carrega(self, client):
        r = client.get("/diarios/novo")
        assert r.status_code == 200
        assert "Identifica".encode() in r.data
