"""database.py — camada de dados (SQLite). Fonte única de acesso ao banco.

ÍNDICE DE SEÇÕES (use Ctrl+F nos banchos "── NOME ──"):
  • Núcleo: get_conn, rows_to_dict, _val/insert_row/update_row, helpers
  • Schema & migrações: init_db, _ensure_columns, _add_column_if_missing
  • FUNCIONÁRIOS · OBRAS · FERRAMENTAS · COMPONENTES · ESTOQUE
  • MOVIMENTAÇÕES (+ lotes, documentos de retirada)
  • KITS (+ locação/retiradas/relatórios)
  • LIXEIRA (soft-delete por arquivamento)
  • USUÁRIOS / AUTH / SESSÕES / ACCESS LOG · USUÁRIOS PENDENTES
  • MANUTENÇÕES · ESTOQUE MOVIMENTOS · ANÁLISE/DASHBOARD · BUSCA · PEDIDOS · SEED

Nota de arquitetura: a aplicação é um monólito modular. Este arquivo mantém a
interface de persistência e delega regras transacionais aos módulos em services/
(estoque, pedidos, kits, manutenção e componentes). A extração dos demais domínios
continua acompanhando a revisão de seus fluxos.
"""
from brasil import agora_br, hoje_br
import sqlite3, os, datetime, hashlib, secrets, hmac, json as _json, math
import re as _re, unicodedata as _ud, difflib as _difflib
from exceptions import (
    ValidationError, CampoObrigatorioError, StatusInvalidoError,
    FerramentaNotFoundError,
)

from runtime_config import DATABASE_PATH
from brasil import numero_seguro
from validacao import normalizar_datas

DB_PATH = str(DATABASE_PATH)

# ── Constantes de negócio ──────────────────────────────────────────
FERRAMENTA_STATUS_VALIDOS    = {"Disponível", "Em Uso", "Manutenção", "Para peças"}
HASH_ALGORITHM               = "sha256"
HASH_ITERATIONS              = 600_000
LOGIN_FAILURE_WINDOW_MINUTES = 30
DOC_NUMBER_FORMAT            = "RET-{year}-{seq:04d}"
SCORE_PENALTY_PER_ACTIVE_MOV = 5

def _unaccent(s):
    """Dobra acento e caixa: 'João' → 'joao'. Registrada como função SQL em
    get_conn para os filtros das listagens.

    O LIKE do SQLite só dobra caixa em ASCII, então 'JOÃO' não casa com 'joão' e
    'joao' nunca casa com 'João'. Sistema brasileiro cheio de nome próprio —
    sem isso o filtro erra no uso normal.
    """
    if s is None:
        return None
    return "".join(c for c in _ud.normalize("NFD", str(s))
                   if _ud.category(c) != "Mn").lower()


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Espera o lock em vez de falhar na hora com "database is locked"
    # (PA roda múltiplos workers → escritas concorrentes).
    conn.execute("PRAGMA busy_timeout = 5000")
    # WAL: leituras não bloqueiam escritas (e vice-versa) — melhor concorrência.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.create_function("unaccent", 1, _unaccent, deterministic=True)
    conn.create_function("hoje_br", 0, lambda: hoje_br().isoformat())
    return conn

def rows_to_dict(rows):
    return [dict(r) for r in rows] if rows else []

# ── Helpers genericos CRUD ────────────────────────────────────
def _val(d, key, default):
    """Resolve valor de d[key]. Se default e callable, chama default(d) (ignora key)."""
    if callable(default):
        return default(d)
    return d.get(key, default)

def insert_row(conn, table, fields, d):
    """
    INSERT generico. fields = list de tuplas (coluna, chave_dict, default_ou_callable).
    Ex: [("nome","nome",None), ("status","status","Ativo"), ("valor","valor", lambda x:_safe_float(x.get("valor")))]
    """
    d = normalizar_datas(table, d)
    cols = [f[0] for f in fields]
    vals = [_val(d, f[1], f[2]) for f in fields]
    placeholders = ",".join(["?"] * len(cols))
    conn.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})", vals)
    conn.commit()

def update_row(conn, table, fields, id_, d):
    """UPDATE generico. Mesma assinatura de insert_row + id_."""
    d = normalizar_datas(table, d)
    cols = [f[0] for f in fields]
    vals = [_val(d, f[1], f[2]) for f in fields]
    setter = ",".join(f"{c}=?" for c in cols)
    vals.append(id_)
    conn.execute(f"UPDATE {table} SET {setter} WHERE id=?", vals)
    conn.commit()

def init_db(seed=False):
    conn = get_conn()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS funcionarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL, funcao TEXT, telefone TEXT, email TEXT,
        status TEXT DEFAULT 'Ativo', data_admissao TEXT, observacoes TEXT
    );
    CREATE TABLE IF NOT EXISTS obras (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL, cliente TEXT, endereco TEXT,
        status TEXT DEFAULT 'Orçamento', data_inicio TEXT, data_fim TEXT,
        valor REAL DEFAULT 0, equipe TEXT, observacoes TEXT
    );
    CREATE TABLE IF NOT EXISTS ferramentas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo TEXT NOT NULL, numero_tipo INTEGER NOT NULL DEFAULT 1,
        status TEXT DEFAULT 'Disponível', local TEXT DEFAULT 'Depósito',
        responsavel_id INTEGER, responsavel_nome TEXT,
        marca TEXT DEFAULT '',
        observacoes TEXT, data_cadastro TEXT
    );
    CREATE TABLE IF NOT EXISTS componentes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ferramenta_id INTEGER NOT NULL, nome TEXT NOT NULL,
        status TEXT DEFAULT 'OK', quantidade INTEGER DEFAULT 1, observacoes TEXT,
        FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id)
    );
    CREATE TABLE IF NOT EXISTS estoque (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        produto TEXT NOT NULL, categoria TEXT, unidade TEXT DEFAULT 'UN',
        quantidade REAL DEFAULT 0, estoque_min REAL DEFAULT 0,
        preco_unit REAL DEFAULT 0, fornecedor TEXT, observacoes TEXT
    );
    CREATE TABLE IF NOT EXISTS movimentacoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ferramenta_id INTEGER, ferramenta_desc TEXT,
        origem TEXT NOT NULL, destino TEXT NOT NULL,
        responsavel_id INTEGER, responsavel_nome TEXT,
        data TEXT NOT NULL, data_retorno TEXT, motivo TEXT,
        status TEXT DEFAULT 'Ativa'
    );
    CREATE TABLE IF NOT EXISTS kits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo TEXT, nome TEXT NOT NULL,
        status TEXT DEFAULT 'Disponível', responsavel TEXT, obra TEXT,
        data_saida TEXT, data_retorno TEXT, descricao TEXT
    );
    CREATE TABLE IF NOT EXISTS kit_itens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kit_id INTEGER, tipo TEXT, item_id INTEGER,
        item_nome TEXT, quantidade INTEGER DEFAULT 1,
        FOREIGN KEY (kit_id) REFERENCES kits(id)
    );
    CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        nome TEXT NOT NULL,
        senha_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        role TEXT DEFAULT 'user',
        ativo INTEGER DEFAULT 1,
        perm_ferramentas INTEGER DEFAULT 1,
        perm_movimentacoes INTEGER DEFAULT 1,
        perm_kits INTEGER DEFAULT 1,
        perm_estoque INTEGER DEFAULT 1,
        perm_obras INTEGER DEFAULT 1,
        perm_funcionarios INTEGER DEFAULT 1,
        perm_relatorios INTEGER DEFAULT 1,
        perm_configuracoes INTEGER DEFAULT 0,
        perm_cadastros INTEGER DEFAULT 1,
        perm_visualizacao INTEGER DEFAULT 0,
        funcionario_id INTEGER,
        created_at TEXT,
        last_login TEXT
    );
    CREATE TABLE IF NOT EXISTS login_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT, ip TEXT,
        sucesso INTEGER DEFAULT 0,
        timestamp TEXT
    );
    CREATE TABLE IF NOT EXISTS access_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario_id INTEGER, username TEXT,
        acao TEXT, ip TEXT, timestamp TEXT
    );
    CREATE TABLE IF NOT EXISTS documentos_retirada (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        numero TEXT UNIQUE,
        movimentacao_id INTEGER,
        ferramenta_label TEXT,
        origem TEXT, destino TEXT,
        responsavel TEXT, data TEXT,
        data_retorno_prev TEXT, motivo TEXT,
        emitido_por TEXT, timestamp TEXT
    );
    CREATE TABLE IF NOT EXISTS kit_relatorios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kit_id INTEGER, kit_nome TEXT, kit_codigo TEXT,
        obra TEXT, responsavel TEXT,
        data_saida TEXT, itens_json TEXT,
        emitido_por TEXT, timestamp TEXT
    );
    CREATE TABLE IF NOT EXISTS estoque_movimentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        estoque_id INTEGER, produto TEXT,
        tipo TEXT, quantidade REAL,
        origem TEXT, referencia TEXT,
        usuario TEXT, timestamp TEXT
    );
    CREATE TABLE IF NOT EXISTS manutencoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ferramenta_id INTEGER,
        ferramenta_ref_id INTEGER,
        ferramenta_label TEXT,
        tipo TEXT DEFAULT 'Preventiva',
        descricao TEXT,
        custo REAL DEFAULT 0,
        data_entrada TEXT,
        data_retorno_prev TEXT,
        data_retorno_real TEXT,
        status TEXT DEFAULT 'Em Manutenção',
        responsavel TEXT,
        observacoes TEXT,
        FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS categorias_ferramenta (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT UNIQUE NOT NULL
    );
    CREATE TABLE IF NOT EXISTS marcas_ferramenta (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT UNIQUE NOT NULL
    );
    CREATE TABLE IF NOT EXISTS usuarios_pendentes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        username TEXT NOT NULL,
        senha_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS pedidos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        solicitante TEXT NOT NULL,
        funcionario_id INTEGER,
        obra TEXT,
        data_pedido TEXT NOT NULL DEFAULT (date('now','localtime')),
        data_conclusao TEXT,
        status TEXT DEFAULT 'Pendente',
        observacoes TEXT,
        criado_por TEXT
    );
    CREATE TABLE IF NOT EXISTS pedido_itens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        pedido_id INTEGER NOT NULL,
        tipo TEXT NOT NULL DEFAULT 'outro',
        item_id INTEGER,
        item_nome TEXT NOT NULL,
        quantidade REAL DEFAULT 1,
        unidade TEXT DEFAULT 'UN',
        status_item TEXT DEFAULT 'Pendente',
        quantidade_atendida REAL,
        motivo_falta TEXT,
        FOREIGN KEY (pedido_id) REFERENCES pedidos(id) ON DELETE CASCADE
    );
    """)
    conn.commit()
    _ensure_columns(conn)
    _seed_admin(conn)
    if seed:
        _seed_demo(conn)
    conn.close()

def _ensure_columns(conn):
    """Migrations idempotentes: adiciona colunas que não existem em bancos antigos.
    Também garante tabelas auxiliares (rate_limit_attempts, user_sessions).
    """
    _add_column_if_missing(conn, "ferramentas", "marca", "TEXT DEFAULT ''")
    # Histórico de manutenção deve sobreviver à exclusão/descarte da máquina.
    # Bancos antigos usavam ferramenta_id NOT NULL sem ON DELETE SET NULL e
    # precisam de reconstrução transacional da tabela para alterar a constraint.
    _ensure_manutencoes_history_schema(conn)
    # Tabela persistente do rate limiter (substitui dict em memória)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS rate_limit_attempts (
            scope TEXT    NOT NULL,
            key   TEXT    NOT NULL,
            ts    INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rate_limit_scope_key_ts
        ON rate_limit_attempts(scope, key, ts)
    """)
    # Sessões ativas (presença online + force disconnect)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            session_token TEXT    UNIQUE NOT NULL,
            ip            TEXT,
            user_agent    TEXT,
            created_at    TEXT    NOT NULL,
            last_seen     TEXT    NOT NULL,
            FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_sessions_user_lastseen
        ON user_sessions(user_id, last_seen)
    """)
    # Permissão de visualização (read-only) + vínculo usuário↔funcionário
    _add_column_if_missing(conn, "usuarios", "perm_visualizacao", "INTEGER DEFAULT 0")
    _add_column_if_missing(conn, "usuarios", "funcionario_id", "INTEGER")
    # Locação de kits: retiradas múltiplas simultâneas + devolução tolerante
    conn.execute("""
        CREATE TABLE IF NOT EXISTS kit_retiradas (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            kit_id              INTEGER NOT NULL,
            kit_nome            TEXT,
            responsavel_id      INTEGER,
            responsavel_nome    TEXT,
            retirado_por        TEXT,
            data_saida          TEXT NOT NULL,
            status              TEXT DEFAULT 'Em Campo',
            itens_json          TEXT,
            faltou_estoque_json TEXT,
            data_devolucao      TEXT,
            devolvido_por       TEXT,
            aprovado_por        TEXT,
            devolucao_json      TEXT,
            FOREIGN KEY (kit_id) REFERENCES kits(id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_kit_retiradas_status
        ON kit_retiradas(status, responsavel_id)
    """)
    # Documento de retirada multi-itens (nota fiscal simplificada)
    _add_column_if_missing(conn, "documentos_retirada", "itens_json", "TEXT")
    _add_column_if_missing(conn, "documentos_retirada", "mov_ids_json", "TEXT")
    # Saída em lote: agrupa N ferramentas numa única movimentação (lote_id
    # compartilhado). Cada ferramenta segue 1 linha (preserva care score,
    # histórico e dashboard por item). nao_devolvida = sinalização de pendência.
    _add_column_if_missing(conn, "movimentacoes", "lote_id", "TEXT")
    _add_column_if_missing(conn, "movimentacoes", "nao_devolvida", "INTEGER DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mov_lote ON movimentacoes(lote_id)")
    # Índices em colunas muito filtradas (WHERE/JOIN) — ganho de leitura.
    for ddl in (
        "CREATE INDEX IF NOT EXISTS idx_mov_status ON movimentacoes(status)",
        "CREATE INDEX IF NOT EXISTS idx_mov_ferramenta ON movimentacoes(ferramenta_id)",
        "CREATE INDEX IF NOT EXISTS idx_mov_responsavel ON movimentacoes(responsavel_id)",
        "CREATE INDEX IF NOT EXISTS idx_mov_data ON movimentacoes(data)",
        "CREATE INDEX IF NOT EXISTS idx_estmov_estoque ON estoque_movimentos(estoque_id)",
        "CREATE INDEX IF NOT EXISTS idx_manut_ferramenta ON manutencoes(ferramenta_id)",
        "CREATE INDEX IF NOT EXISTS idx_comp_ferramenta ON componentes(ferramenta_id)",
        "CREATE INDEX IF NOT EXISTS idx_ferr_status ON ferramentas(status)",
        "CREATE INDEX IF NOT EXISTS idx_ferr_tipo ON ferramentas(tipo)",
        "CREATE INDEX IF NOT EXISTS idx_peditens_pedido ON pedido_itens(pedido_id)",
        "CREATE INDEX IF NOT EXISTS idx_kititens_kit ON kit_itens(kit_id)",
    ):
        conn.execute(ddl)
    # Lixeira: arquiva exclusões (snapshot JSON) para recuperação pelo admin.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS lixeira (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo         TEXT NOT NULL,
            ref_id       INTEGER,
            rotulo       TEXT,
            snapshot_json TEXT NOT NULL,
            excluido_por TEXT,
            excluido_em  TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lixeira_tipo ON lixeira(tipo)")
    # Centro de custo + itens controlados por funcionário.
    # `epi` é mantido por retrocompatibilidade; `tipo_item` é a classificação
    # canônica usada pela interface: Estoque, EPI ou Uniforme.
    _add_column_if_missing(conn, "estoque", "epi", "INTEGER DEFAULT 0")
    _add_column_if_missing(conn, "estoque", "ca", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "estoque", "tipo_item", "TEXT DEFAULT 'Estoque'")
    _add_column_if_missing(conn, "estoque", "tamanho", "TEXT DEFAULT ''")
    conn.execute(
        "UPDATE estoque SET tipo_item='EPI', epi=1 "
        "WHERE (COALESCE(epi,0)=1 OR LOWER(TRIM(COALESCE(categoria,'')))='epi') "
        "AND COALESCE(tipo_item,'Estoque')='Estoque'"
    )
    conn.execute(
        "UPDATE estoque SET tipo_item='Uniforme' "
        "WHERE LOWER(TRIM(COALESCE(categoria,''))) IN ('uniforme','uniformes') "
        "AND COALESCE(tipo_item,'Estoque')='Estoque'"
    )
    # estoque_movimentos: vínculo da SAÍDA a obra (centro de custo) ou funcionário
    # (entrega de EPI) + snapshot do custo no momento + CA entregue.
    _add_column_if_missing(conn, "estoque_movimentos", "obra_id", "INTEGER")
    _add_column_if_missing(conn, "estoque_movimentos", "funcionario_id", "INTEGER")
    _add_column_if_missing(conn, "estoque_movimentos", "valor_unit", "REAL DEFAULT 0")
    _add_column_if_missing(conn, "estoque_movimentos", "valor_total", "REAL DEFAULT 0")
    _add_column_if_missing(conn, "estoque_movimentos", "ca", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "estoque_movimentos", "item_tipo", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "estoque_movimentos", "item_tamanho", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "estoque_movimentos", "funcionario_nome", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "estoque_movimentos", "funcionario_funcao", "TEXT DEFAULT ''")
    # Antes de existir Uniforme, toda saída com funcionário era necessariamente
    # EPI. O backfill preserva essas fichas antigas sem depender do item ainda existir.
    conn.execute(
        "UPDATE estoque_movimentos SET item_tipo='EPI' "
        "WHERE funcionario_id IS NOT NULL AND TRIM(COALESCE(item_tipo,''))=''"
    )
    conn.execute(
        "UPDATE estoque_movimentos SET funcionario_nome=COALESCE(("
        "SELECT nome FROM funcionarios f WHERE f.id=estoque_movimentos.funcionario_id), '') "
        "WHERE funcionario_id IS NOT NULL AND TRIM(COALESCE(funcionario_nome,''))=''"
    )
    conn.execute(
        "UPDATE estoque_movimentos SET funcionario_funcao=COALESCE(("
        "SELECT funcao FROM funcionarios f WHERE f.id=estoque_movimentos.funcionario_id), '') "
        "WHERE funcionario_id IS NOT NULL AND TRIM(COALESCE(funcionario_funcao,''))=''"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_estmov_obra ON estoque_movimentos(obra_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_estmov_func ON estoque_movimentos(funcionario_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_estoque_tipo ON estoque(tipo_item)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_estmov_item_tipo ON estoque_movimentos(item_tipo)")
    # Desligamento com retenção das fichas de entrega por cinco anos.
    _add_column_if_missing(conn, "funcionarios", "excluido_em", "TEXT")
    _add_column_if_missing(conn, "funcionarios", "reter_ate", "TEXT")
    # Pedido vinculado a obra (centro de custo). Mantém coluna `obra` (texto) como snapshot.
    _add_column_if_missing(conn, "pedidos", "obra_id", "INTEGER")

    # ── Diário de Obras (feature 2026-07-01) ─────────────────────────
    # Cadastros reais de cliente/equipe (obras antigas mantêm o texto livre
    # nas colunas `cliente`/`equipe` — snapshot preservado, sem migração).
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS clientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            cnpj_cpf TEXT DEFAULT '',
            contato TEXT DEFAULT '',
            telefone TEXT DEFAULT '',
            email TEXT DEFAULT '',
            observacoes TEXT DEFAULT '',
            ativo INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS equipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            encarregado_id INTEGER,
            observacoes TEXT DEFAULT '',
            ativo INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS equipe_membros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipe_id INTEGER NOT NULL,
            funcionario_id INTEGER NOT NULL,
            funcao_equipe TEXT DEFAULT '',
            ativo INTEGER DEFAULT 1,
            FOREIGN KEY (equipe_id) REFERENCES equipes(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS obra_setores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            obra_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            descricao TEXT DEFAULT '',
            status TEXT DEFAULT 'Liberado'
        );
        CREATE TABLE IF NOT EXISTS diarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero TEXT UNIQUE,
            obra_id INTEGER NOT NULL,
            setor_id INTEGER,
            equipe_id INTEGER,
            equipe_nome TEXT DEFAULT '',
            data TEXT NOT NULL,
            hora_inicio TEXT DEFAULT '',
            hora_fim TEXT DEFAULT '',
            clima TEXT DEFAULT '',
            status_area TEXT DEFAULT 'Liberada',
            resumo TEXT DEFAULT '',
            equipamentos TEXT DEFAULT '',
            dds INTEGER,
            dds_tema TEXT DEFAULT '',
            epis INTEGER,
            area_isolada INTEGER DEFAULT 0,
            trabalho_altura INTEGER DEFAULT 0,
            plataforma INTEGER DEFAULT 0,
            andaime INTEGER DEFAULT 0,
            escada INTEGER DEFAULT 0,
            houve_incidente INTEGER DEFAULT 0,
            obs_seguranca TEXT DEFAULT '',
            sem_pendencias INTEGER DEFAULT 0,
            status TEXT DEFAULT 'Rascunho',
            responsavel TEXT DEFAULT '',
            aprovado_por TEXT DEFAULT '',
            data_aprovacao TEXT DEFAULT '',
            obs_revisao TEXT DEFAULT '',
            criado_em TEXT,
            atualizado_em TEXT
        );
        CREATE TABLE IF NOT EXISTS diario_servicos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diario_id INTEGER NOT NULL,
            descricao TEXT NOT NULL,
            local_especifico TEXT DEFAULT '',
            percentual REAL,
            observacoes TEXT DEFAULT '',
            FOREIGN KEY (diario_id) REFERENCES diarios(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS diario_efetivo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diario_id INTEGER NOT NULL,
            funcionario_id INTEGER,
            nome TEXT NOT NULL,
            funcao_dia TEXT DEFAULT '',
            hora_inicio TEXT DEFAULT '',
            hora_fim TEXT DEFAULT '',
            observacoes TEXT DEFAULT '',
            FOREIGN KEY (diario_id) REFERENCES diarios(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS diario_materiais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diario_id INTEGER NOT NULL,
            material TEXT NOT NULL,
            quantidade TEXT DEFAULT '',
            unidade TEXT DEFAULT '',
            cor TEXT DEFAULT '',
            observacoes TEXT DEFAULT '',
            FOREIGN KEY (diario_id) REFERENCES diarios(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS diario_pendencias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diario_id INTEGER NOT NULL,
            tipo TEXT DEFAULT 'Outro',
            descricao TEXT NOT NULL,
            responsavel_solucao TEXT DEFAULT '',
            prazo TEXT DEFAULT '',
            status TEXT DEFAULT 'Aberta',
            FOREIGN KEY (diario_id) REFERENCES diarios(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS diario_fotos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diario_id INTEGER NOT NULL,
            arquivo TEXT NOT NULL,
            categoria TEXT DEFAULT 'Outros',
            legenda TEXT DEFAULT '',
            ordem INTEGER DEFAULT 0,
            enviado_por TEXT DEFAULT '',
            timestamp TEXT,
            FOREIGN KEY (diario_id) REFERENCES diarios(id) ON DELETE CASCADE
        );
    """)
    # Obra ganha vínculo opcional a cadastro real (texto antigo preservado).
    _add_column_if_missing(conn, "obras", "cliente_id", "INTEGER")
    _add_column_if_missing(conn, "obras", "equipe_id", "INTEGER")
    # Permissão do módulo Diário (conta aprovada nasce sem permissão — admin concede).
    _add_column_if_missing(conn, "usuarios", "perm_diario", "INTEGER DEFAULT 0")
    _add_column_if_missing(conn, "usuarios", "permissoes_json", "TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_diarios_obra ON diarios(obra_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_diarios_data ON diarios(data)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_diarios_status ON diarios(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_diario_pend_status ON diario_pendencias(status)")
    # login_attempts é varrida a cada login (count_failures / _by_ip). Sem índice
    # era full scan crescente. Cobre os dois WHERE: (ip,ts) e (username,ip,ts).
    conn.execute("CREATE INDEX IF NOT EXISTS idx_login_ip_ts ON login_attempts(ip, timestamp)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_login_user_ip_ts ON login_attempts(username, ip, timestamp)")
    conn.commit()
    # Índice da busca global. Por último: os triggers dependem de todas as
    # tabelas acima já existirem (diarios inclusive).
    from services.diarios import ensure_schema as ensure_diarios_schema
    ensure_diarios_schema(conn, _add_column_if_missing)
    from services.setores import ensure_schema as ensure_setores_schema
    ensure_setores_schema(conn, _add_column_if_missing)
    from services.funcionarios import ensure_schema as ensure_funcionarios_schema
    ensure_funcionarios_schema(conn, _add_column_if_missing)
    from services.equipes import ensure_schema as ensure_equipes_schema
    ensure_equipes_schema(conn, _add_column_if_missing)
    from services.clientes import ensure_schema as ensure_clientes_schema
    ensure_clientes_schema(conn, _add_column_if_missing)
    from services.obras import ensure_schema as ensure_obras_schema
    ensure_obras_schema(conn, _add_column_if_missing)
    from services.movimentacoes import ensure_schema as ensure_movimentacoes_schema
    ensure_movimentacoes_schema(conn, _add_column_if_missing)
    from services.ferramentas import ensure_schema as ensure_ferramentas_schema
    ensure_ferramentas_schema(conn, _add_column_if_missing)
    from services.familias_ferramentas import ensure_schema as ensure_familias_schema
    ensure_familias_schema(conn, _add_column_if_missing)
    from services.categorias_ferramentas import ensure_schema as ensure_categorias_schema
    ensure_categorias_schema(conn)
    from services.ferramentas_pecas import ensure_schema as ensure_pecas_schema
    ensure_pecas_schema(conn, _add_column_if_missing)
    from services.componentes import ensure_schema as ensure_componentes_schema
    ensure_componentes_schema(conn, _add_column_if_missing)
    from services.estoque import ensure_schema
    ensure_schema(conn, _add_column_if_missing)
    from services.epi import ensure_schema as ensure_epi_schema
    ensure_epi_schema(conn, _add_column_if_missing)
    from services.pedidos import ensure_schema as ensure_pedidos_schema
    from services.kits import ensure_schema as ensure_kits_schema
    ensure_kits_schema(conn, _add_column_if_missing)
    ensure_pedidos_schema(conn, _add_column_if_missing)
    _ensure_busca_index(conn)

def _add_column_if_missing(conn, table, column, ddl):
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        conn.commit()

def _ensure_manutencoes_history_schema(conn):
    """Migra ``manutencoes`` para preservar histórico após excluir ferramenta.

    ``ferramenta_id`` continua sendo o vínculo vivo e vira NULL no descarte.
    ``ferramenta_ref_id`` é o identificador histórico imutável usado para somar
    reincidências mesmo depois de o vínculo vivo desaparecer.
    """
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(manutencoes)").fetchall()}
    if not cols:
        return
    fks = conn.execute("PRAGMA foreign_key_list(manutencoes)").fetchall()
    fk_set_null = any(
        r["from"] == "ferramenta_id" and (r["on_delete"] or "").upper() == "SET NULL"
        for r in fks
    )
    precisa_reconstruir = cols["ferramenta_id"]["notnull"] or not fk_set_null
    if precisa_reconstruir:
        ref_expr = (
            "COALESCE(ferramenta_ref_id,ferramenta_id)"
            if "ferramenta_ref_id" in cols else "ferramenta_id"
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE manutencoes_nova (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ferramenta_id INTEGER,
                    ferramenta_ref_id INTEGER,
                    ferramenta_label TEXT,
                    tipo TEXT DEFAULT 'Preventiva',
                    descricao TEXT,
                    custo REAL DEFAULT 0,
                    data_entrada TEXT,
                    data_retorno_prev TEXT,
                    data_retorno_real TEXT,
                    status TEXT DEFAULT 'Em Manutenção',
                    responsavel TEXT,
                    observacoes TEXT,
                    FOREIGN KEY (ferramenta_id) REFERENCES ferramentas(id) ON DELETE SET NULL
                )
            """)
            conn.execute(
                "INSERT INTO manutencoes_nova "
                "(id,ferramenta_id,ferramenta_ref_id,ferramenta_label,tipo,descricao,custo,"
                "data_entrada,data_retorno_prev,data_retorno_real,status,responsavel,observacoes) "
                "SELECT id,ferramenta_id," + ref_expr + ",ferramenta_label,tipo,descricao,custo,"
                "data_entrada,data_retorno_prev,data_retorno_real,status,responsavel,observacoes "
                "FROM manutencoes"
            )
            conn.execute("DROP TABLE manutencoes")
            conn.execute("ALTER TABLE manutencoes_nova RENAME TO manutencoes")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    else:
        _add_column_if_missing(conn, "manutencoes", "ferramenta_ref_id", "INTEGER")
    conn.execute(
        "UPDATE manutencoes SET ferramenta_ref_id=ferramenta_id "
        "WHERE ferramenta_ref_id IS NULL AND ferramenta_id IS NOT NULL"
    )
    conn.commit()

# ── Helpers ──────────────────────────────────────────────────
def _safe_json_loads(s, default=None):
    """JSON corrompido no banco não pode derrubar a página — devolve default."""
    if default is None:
        default = []
    try:
        return _json.loads(s or "null") or default
    except (ValueError, TypeError):
        return default

def next_numero_tipo(conn, tipo):
    r = conn.execute("SELECT MAX(numero_tipo) FROM ferramentas WHERE tipo=?", (tipo,)).fetchone()
    return (r[0] or 0) + 1

def locais_disponiveis(conn):
    obras = conn.execute("SELECT nome FROM obras WHERE status='Em Andamento'").fetchall()
    fixed = ["Depósito", "Oficina", "Veículo"]
    return fixed + [o["nome"] for o in obras]

# ── FUNCIONÁRIOS ─────────────────────────────────────────────
def get_funcionarios(conn, filtro="", status=""):
    # Funcionários desligados por exclusão deixam de aparecer na operação, mas
    # permanecem guardados para as fichas legais de EPI/Uniforme por cinco anos.
    q = "SELECT * FROM funcionarios WHERE excluido_em IS NULL"
    p = []
    if filtro:
        # Mesmos campos da busca global (antes só `nome`) e insensível a acento.
        q += (" AND unaccent(COALESCE(nome,'') || ' ' || COALESCE(funcao,''))"
              " LIKE unaccent(?) ESCAPE '\\'")
        p.append(f"%{_like_escape(filtro)}%")
    if status:
        q += " AND status=?"; p.append(status)
    return rows_to_dict(conn.execute(q + " ORDER BY nome", p).fetchall())

def get_funcionario(conn, id_):
    return dict(conn.execute(
        "SELECT * FROM funcionarios WHERE id=? AND excluido_em IS NULL", (id_,)
    ).fetchone() or {})

def get_funcionario_retido(conn, id_):
    """Funcionário operacional ou desligado ainda dentro da retenção de 5 anos."""
    return dict(conn.execute(
        "SELECT * FROM funcionarios WHERE id=? AND "
        "(excluido_em IS NULL OR (reter_ate IS NOT NULL AND date(reter_ate)>=hoje_br()))",
        (id_,)
    ).fetchone() or {})
_FUNCIONARIO_FIELDS = [
    ("nome",          "nome",          None),
    ("funcao",        "funcao",        ""),
    ("telefone",      "telefone",      ""),
    ("email",         "email",         ""),
    ("status",        "status",        "Ativo"),
    ("data_admissao", "data_admissao", ""),
    ("observacoes",   "observacoes",   ""),
]
def insert_funcionario(conn, d, *, chave=None, quem=''):
    from services.funcionarios import criar
    return criar(conn,d,chave=chave,quem=quem)

def update_funcionario(conn, id_, d, *, versao=None, quem=''):
    from services.funcionarios import editar
    return editar(conn,id_,d,versao=versao,quem=quem)
def delete_funcionario(conn, id_, quem="", *, versao=None, chave=None):
    from services.funcionarios import excluir
    return excluir(conn,id_,quem,versao=versao,chave=chave)


def _delete_funcionario(conn, id_, quem=""):
    """Remove da operação e preserva por 5 anos quando há entrega pessoal.

    Sem entrega de EPI/Uniforme, a exclusão continua física. Com entrega, o registro
    é desligado (soft delete), some das telas operacionais e segue consultável nas
    fichas até `reter_ate`.
    """
    atual = conn.execute(
        "SELECT * FROM funcionarios WHERE id=? AND excluido_em IS NULL", (id_,)
    ).fetchone()
    if not atual:
        return
    tem_entrega = conn.execute(
        "SELECT 1 FROM estoque_movimentos WHERE funcionario_id=? AND tipo='Saída' "
        "AND COALESCE(NULLIF(item_tipo,''),'EPI') IN ('EPI','Uniforme') LIMIT 1", (id_,)
    ).fetchone()
    if not tem_entrega:
        snap = _snapshot(conn, "funcionarios", "id=?", (id_,))
        if snap:
            arquivar(conn, "funcionario", id_, snap["pai"].get("nome", ""), snap, quem)
    # O serviço já conferiu os vínculos sob a mesma reserva de escrita.
    # Não limpar responsabilidades nem composição de equipes implicitamente.
    if tem_entrega:
        conn.execute(
            "UPDATE funcionarios SET status='Desligado', excluido_em=?, "
            "reter_ate=date(hoje_br(),'+5 years') WHERE id=?",
            (_now(), id_)
        )
        # O trigger de UPDATE reindexa a linha; removemos em seguida para que o
        # desligado não apareça na busca operacional.
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='busca_idx'"
        ).fetchone():
            conn.execute(
                "DELETE FROM busca_idx WHERE tipo='funcionario' AND ref_id=?", (id_,)
            )
    else:
        conn.execute("DELETE FROM funcionarios WHERE id=?", (id_,))

# ── OBRAS ─────────────────────────────────────────────────────
def get_obras(conn, filtro_status=""):
    q = "SELECT * FROM obras"
    p = []
    if filtro_status: q += " WHERE status=?"; p.append(filtro_status)
    return rows_to_dict(conn.execute(q + " ORDER BY data_inicio DESC", p).fetchall())

def get_obra(conn, id_): return dict(conn.execute("SELECT * FROM obras WHERE id=?", (id_,)).fetchone() or {})
def insert_obra(conn, d, *, chave=None, quem=''):
    from services.obras import criar
    return criar(conn, d, chave=chave, quem=quem)


def update_obra(conn, id_, d, *, versao=None, quem=''):
    from services.obras import editar
    return editar(conn, id_, d, versao=versao, quem=quem)

# ── FERRAMENTAS ───────────────────────────────────────────────
def get_ferramentas(conn, filtro="", status="", limit=None):
    q = "SELECT * FROM ferramentas WHERE 1=1"
    p = []
    if filtro:
        # numero_tipo entra no filtro: a tela mostra "Furadeira 1", então digitar
        # isso precisa achar. Insensível a acento, igual à busca global.
        q += (" AND unaccent(COALESCE(tipo,'') || ' ' || COALESCE(numero_tipo,'')"
              " || ' ' || COALESCE(local,'') || ' ' || COALESCE(responsavel_nome,''))"
              " LIKE unaccent(?) ESCAPE '\\'")
        p.append(f"%{_like_escape(filtro)}%")
    if status: q += " AND status=?"; p.append(status)
    q += " ORDER BY tipo, numero_tipo"
    if limit:                      # LIMIT no SQL em vez de materializar tudo e cortar
        q += " LIMIT ?"; p.append(int(limit))
    rows = rows_to_dict(conn.execute(q, p).fetchall())
    for r in rows: r["label"] = f"{r['tipo']} {r['numero_tipo']}"
    return rows

def get_ferramenta(conn, id_):
    r = conn.execute("SELECT * FROM ferramentas WHERE id=?", (id_,)).fetchone()
    if not r: return {}
    d = dict(r); d["label"] = f"{d['tipo']} {d['numero_tipo']}"
    return d

def _resolve_responsavel(conn, raw_id):
    """Retorna (id, nome). Lookup único — evita repetir SELECT funcionarios.
    Levanta ValidationError se raw_id não numérico (fail-loud).
    """
    if not raw_id:
        return None, ""
    try:
        rid = int(raw_id)
    except (ValueError, TypeError):
        raise ValidationError(f"responsavel_id inválido: {raw_id!r}")
    row = conn.execute("SELECT nome FROM funcionarios WHERE id=?", (rid,)).fetchone()
    return rid, (row["nome"] if row else "")

def insert_ferramenta(conn, d, chave=None):
    from services.ferramentas import criar
    return criar(conn, d, chave=chave)


def update_ferramenta(conn, id_, d, versao=None):
    from services.ferramentas import editar
    return editar(conn, id_, d, versao=versao)

# ── COMPONENTES ───────────────────────────────────────────────
def get_componentes(conn, ferramenta_id):
    return rows_to_dict(conn.execute("SELECT * FROM componentes WHERE ferramenta_id=? ORDER BY id", (ferramenta_id,)).fetchall())

def get_componente(conn, id_): return dict(conn.execute("SELECT * FROM componentes WHERE id=?", (id_,)).fetchone() or {})
def insert_componente(conn, ferramenta_id, d, chave=None):
    from services.componentes import criar
    return criar(conn, ferramenta_id, d, chave=chave)


def update_componente(conn, id_, d, versao=None):
    from services.componentes import editar
    return editar(conn, id_, d, versao=versao)

# ── ESTOQUE ───────────────────────────────────────────────────
TIPOS_ESTOQUE = ("Estoque", "EPI", "Uniforme")

def get_estoque(conn, filtro="", limit=None, tipo_item=None):
    q = "SELECT * FROM estoque"
    p = []
    where = []
    if filtro:
        where.append(
            "unaccent(COALESCE(produto,'') || ' ' || COALESCE(categoria,'') || ' ' || "
            "COALESCE(tamanho,'') || ' ' || COALESCE(ca,'')) LIKE unaccent(?) ESCAPE '\\'"
        )
        p.append(f"%{_like_escape(filtro)}%")
    if tipo_item:
        if tipo_item not in TIPOS_ESTOQUE:
            raise ValidationError("Tipo de estoque inválido.")
        if tipo_item == "EPI":
            where.append(
                "(COALESCE(epi,0)=1 OR tipo_item='EPI' OR "
                "LOWER(TRIM(COALESCE(categoria,'')))='epi')"
            )
        elif tipo_item == "Uniforme":
            where.append(
                "(tipo_item='Uniforme' OR LOWER(TRIM(COALESCE(categoria,''))) "
                "IN ('uniforme','uniformes'))"
            )
        else:
            where.append(
                "COALESCE(epi,0)=0 AND COALESCE(tipo_item,'Estoque')='Estoque' "
                "AND LOWER(TRIM(COALESCE(categoria,''))) "
                "NOT IN ('epi','uniforme','uniformes')"
            )
    if where:
        q += " WHERE " + " AND ".join(where)
    q += " ORDER BY categoria, produto"
    if limit:                      # LIMIT no SQL em vez de materializar tudo e cortar
        q += " LIMIT ?"; p.append(int(limit))
    return rows_to_dict(conn.execute(q, p).fetchall())

def get_estoque_item(conn, id_): return dict(conn.execute("SELECT * FROM estoque WHERE id=?", (id_,)).fetchone() or {})
_ESTOQUE_FIELDS = [
    ("produto",     "produto",     None),
    ("categoria",   "categoria",   ""),
    ("unidade",     "unidade",     "UN"),
    ("quantidade",  "quantidade",  lambda d: _safe_qty(d.get("quantidade"))),        # SEC-19: finita, [0,1e6]
    ("estoque_min", "estoque_min", lambda d: _safe_qty(d.get("estoque_min"))),        # SEC-19
    ("preco_unit",  "preco_unit",  lambda d: min(1_000_000.0, max(0.0, _safe_float(d.get("preco_unit"))))),  # finito, piso 0, teto 1M
    ("fornecedor",  "fornecedor",  ""),
    ("observacoes", "observacoes", ""),
    ("epi",         "epi",         lambda d: 1 if d.get("epi") else 0),       # EPI: marca item como EPI
    ("ca",          "ca",          lambda d: (d.get("ca") or "").strip()),    # EPI: nº do CA
    ("tipo_item",   "tipo_item",   "Estoque"),
    ("tamanho",     "tamanho",     lambda d: (d.get("tamanho") or "").strip()),
    ("epi_grupo",   "epi_grupo",   ""),
    ("marca", "marca", ""), ("modelo", "modelo", ""),
    ("codigo_interno", "codigo_interno", ""), ("codigo_barras", "codigo_barras", ""),
    ("localizacao", "localizacao", ""), ("especificacoes", "especificacoes", ""),
]

def _prepara_item_estoque(d):
    d = dict(d)
    d["produto"] = (d.get("produto") or "").strip()
    if not d["produto"]:
        raise CampoObrigatorioError("produto")
    categoria = (d.get("categoria") or "").strip()
    tipo = (d.get("tipo_item") or "").strip()
    if not tipo:
        if d.get("epi") or categoria.casefold() == "epi":
            tipo = "EPI"
        elif categoria.casefold() in ("uniforme", "uniformes"):
            tipo = "Uniforme"
        else:
            tipo = "Estoque"
    if tipo not in TIPOS_ESTOQUE:
        raise ValidationError("Tipo de estoque inválido.")
    d["tipo_item"] = tipo
    d["epi"] = 1 if tipo == "EPI" else 0
    d["ca"] = (d.get("ca") or "").strip()
    d["tamanho"] = (d.get("tamanho") or "").strip()
    d['epi_grupo'] = (d.get('epi_grupo') or '').strip()
    if len(d['epi_grupo']) > 80 or len(d['tamanho']) > 40:
        raise ValidationError('Categoria de EPI: até 80 caracteres. Tamanho: até 40 caracteres.')
    if tipo == "EPI":
        d["categoria"] = "EPI"
        if not d["ca"]:
            raise ValidationError("Informe o CA do EPI antes de cadastrá-lo.")
    elif tipo == "Uniforme":
        d["categoria"] = "Uniformes"
        d["ca"] = ""
        if not d["tamanho"]:
            raise ValidationError("Informe o tamanho do uniforme antes de cadastrá-lo.")
    else:
        d["ca"] = ""
        d["tamanho"] = ""
    if tipo != 'EPI':
        d['epi_grupo'] = ''
    return d

def insert_estoque(conn, d, usuario="Sistema", chave=None, *, foto=None, pasta_fotos=None):
    from services.estoque import criar
    return criar(conn, d, usuario=usuario, chave=chave, foto=foto, pasta_fotos=pasta_fotos)


def update_estoque(conn, id_, d, usuario="Sistema", versao=None, chave=None, *,
                   foto=None, remover_foto=False, pasta_fotos=None):
    from services.estoque import editar
    return editar(conn, id_, d, usuario=usuario, versao=versao, chave=chave,
                  foto=foto, remover_foto=remover_foto, pasta_fotos=pasta_fotos)


# ── MOVIMENTAÇÕES ─────────────────────────────────────────────
def get_movimentacoes(conn, status=""):
    q = "SELECT * FROM movimentacoes WHERE 1=1"
    p = []
    if status: q += " AND status=?"; p.append(status)
    return rows_to_dict(conn.execute(q + " ORDER BY id DESC", p).fetchall())

def insert_movimentacao(conn, d, commit=True):
    from services.transacoes import transacao
    with transacao(conn, commit=commit):
        return _insert_movimentacao(conn, d)


def _insert_movimentacao(conn, d):
    """Registra saída de 1 ferramenta. commit=False permite agrupar N numa
    única transação (saída em lote atômica)."""
    d = normalizar_datas("movimentacoes", d)
    raw_fid = d.get("ferramenta_id")
    f_status = f_tipo = f_num = None
    if raw_fid:
        try:
            f_id = int(raw_fid)
        except (ValueError, TypeError):
            raise ValidationError(f"ferramenta_id inválido: {raw_fid!r}")
        # Uma leitura só: status (validação) + tipo/numero_tipo (descrição do
        # movimento). Antes lia a mesma linha 2x (status aqui, tipo/num depois).
        frow = conn.execute(
            "SELECT tipo, numero_tipo, status FROM ferramentas WHERE id=?", (f_id,)
        ).fetchone()
        if not frow:
            raise FerramentaNotFoundError(f_id)
        f_status, f_tipo, f_num = frow["status"], frow["tipo"], frow["numero_tipo"]
        # Só ferramenta disponível pode ser retirada — evita 2ª saída ativa
        # sobre a mesma ferramenta (Em Uso) ou retirar item em manutenção.
        if f_status not in ("Disponível", None, ""):
            raise ValidationError(f"Ferramenta não está disponível (status: {f_status}).")
    else:
        f_id = None
    resp_id, resp_nome = _resolve_responsavel(conn, d.get("responsavel_id"))
    # Caller pode ter passado nome explícito; preserva se DB lookup falhou.
    resp_nome = resp_nome or d.get("responsavel_nome", "")
    # UPDATE ferramenta + INSERT movimento são atômicos: falha no meio
    # não pode deixar ferramenta marcada Em Uso sem movimento registrado.
    f_desc = ""
    if f_id:
        f_desc = f"{f_tipo} {f_num}"          # reusa a leitura única acima
        reserva = conn.execute(
            "UPDATE ferramentas SET local=?, status='Em Uso', responsavel_id=?, responsavel_nome=? "
            "WHERE id=? AND (status IN ('Disponível','') OR status IS NULL) "
            "AND NOT EXISTS (SELECT 1 FROM movimentacoes WHERE ferramenta_id=ferramentas.id AND status='Ativa')",
            (d.get("destino",""), resp_id, resp_nome, f_id)
        )
        if reserva.rowcount != 1:
            raise ValidationError("Ferramenta já retirada ou indisponível. Atualize a página.")
    cur = conn.execute(
        "INSERT INTO movimentacoes (ferramenta_id,ferramenta_desc,origem,destino,responsavel_id,responsavel_nome,data,data_retorno,motivo,status,lote_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (f_id, f_desc, d.get("origem",""), d.get("destino",""), resp_id, resp_nome,
         d.get("data",""), d.get("data_retorno",""), d.get("motivo",""), "Ativa",
         d.get("lote_id") or None)
    )
    return cur.lastrowid

def _aplicar_conclusao(conn, id_):
    from services.movimentacoes import concluir
    return concluir(conn, id_, commit=False)


def concluir_movimentacao(conn, id_, quem=""):
    from services.movimentacoes import concluir
    return concluir(conn, id_, quem=quem)

# ── SAÍDA EM LOTE (agrupamento por lote_id) ───────────────────────
def _lote_key(m):
    """Chave de agrupamento: lote_id se houver, senão a própria linha (legado)."""
    return m["lote_id"] if m.get("lote_id") else f"single-{m['id']}"

def _montar_lotes(rows, status=None):
    """Agrupa linhas de movimentacoes em lotes (1 entrada por saída). Núcleo
    compartilhado por get_lotes (listagem) e get_lote (1 lote)."""
    lotes = {}
    ordem = []
    identificadores = {}
    for m in rows:
        chave = _lote_key(m)
        identificadores[chave] = min(identificadores.get(chave, m['id']), m['id'])
    for m in rows:
        # Saída corrigida (engano) SOME do lote: não conta no total/em-campo, não
        # aparece na lista/devolver/editar. Um lote 100% corrigido nem é criado
        # (nenhuma linha o popula), então desaparece da tela por completo.
        if m.get("status") == "Corrigida":
            continue
        k = _lote_key(m)
        if k not in lotes:
            lotes[k] = {
                "lote_id": k,
                "mov_ids": [],
                "itens": [],
                "responsavel_nome": m.get("responsavel_nome") or "",
                "responsavel_id": m.get("responsavel_id"),
                "destino": m.get("destino") or "",
                "origem": m.get("origem") or "",
                "data": m.get("data") or "",
                "data_retorno": m.get("data_retorno") or "",
                "motivo": m.get("motivo") or "",
            }
            ordem.append(k)
        lotes[k]["mov_ids"].append(m["id"])
        lotes[k]["itens"].append({
            "mov_id": m["id"],
            "ferramenta_id": m.get("ferramenta_id"),
            "ferramenta_desc": m.get("ferramenta_desc") or "Não informado",
            "origem": m.get("origem") or "",
            "status": m.get("status") if m.get("status") in ('Ativa', 'Concluída') else 'A conferir',
            "status_original": m.get("status"),
            "nao_devolvida": bool(m.get("nao_devolvida")),
            "devolvido_em": m.get("devolvido_em"),
            "devolvido_por": m.get("devolvido_por"),
        })
    result = []
    for k in ordem:
        lt = lotes[k]
        em_campo = [i for i in lt["itens"] if i["status"] == "Ativa"]
        lt["total"] = len(lt["itens"])
        lt["em_campo"] = len(em_campo)
        lt["devolvidos"] = sum(i['status'] == 'Concluída' for i in lt['itens'])
        lt['a_conferir'] = sum(i['status'] == 'A conferir' for i in lt['itens'])
        lt["pendencias"] = sum(1 for i in lt["itens"] if i["nao_devolvida"])
        lt["status"] = "Ativa" if em_campo else ('A conferir' if lt['a_conferir'] else 'Concluída')
        lt["primeiro_id"] = lt["mov_ids"][0]
        lt['id_exibicao'] = identificadores[k]
        if status == 'A conferir' and not lt['a_conferir']:
            continue
        if status and status != 'A conferir' and lt["status"] != status:
            continue
        result.append(lt)
    return result

def get_lotes(conn, status=None, limit=500):
    """Agrupa movimentações por lote → 1 entrada por saída.

    status: 'Ativa' (lote com ≥1 item em campo) ou 'Concluída' (tudo devolvido).
    limit: nº máx. de linhas lidas (recentes primeiro); None lê todos os registros
    para não omitir movimentações ativas antigas nem cortar lotes pela metade.
    Cada lote traz a lista de itens (cada um com seu status individual).
    """
    rows = rows_to_dict(conn.execute(
        "SELECT * FROM movimentacoes ORDER BY id DESC LIMIT ?",
        (-1 if limit is None else limit,)
    ).fetchall())
    return _montar_lotes(rows, status)

def get_lote(conn, lote_id):
    """Retorna 1 lote (mesma estrutura de get_lotes) ou {} se inexistente.
    Query DIRETA pelo lote (usa idx_mov_lote) — antes carregava a tabela
    movimentacoes INTEIRA (limit=10**9) só pra achar um lote."""
    if isinstance(lote_id, str) and lote_id.startswith("single-"):
        # Lote legado (movimentação avulsa, sem lote_id): a chave é "single-<id>".
        # _lote_key trata lote_id vazio ('') como single também — daí o OR ''.
        try:
            mid = int(lote_id.split("-", 1)[1])
        except (ValueError, IndexError):
            return {}
        rows = rows_to_dict(conn.execute(
            "SELECT * FROM movimentacoes WHERE id=? AND (lote_id IS NULL OR lote_id='')",
            (mid,)
        ).fetchall())
    else:
        rows = rows_to_dict(conn.execute(
            "SELECT * FROM movimentacoes WHERE lote_id=? ORDER BY id DESC", (lote_id,)
        ).fetchall())
    lotes = _montar_lotes(rows)
    return lotes[0] if lotes else {}

def devolver_lote(conn, lote_id, mov_ids_devolver, quem="", *, versao=None, chave=None, funcionario_permitido=None):
    from services.movimentacoes import devolver_lote as devolver
    return devolver(conn, lote_id, mov_ids_devolver, quem=quem, versao=versao, chave=chave, funcionario_permitido=funcionario_permitido)


def _sincronizar_documento_lote(conn, lote_id, documento_id):
    """Mantém o comprovante igual ao lote após inclusão/correção de itens.

    Movimentações concluídas permanecem no documento porque realmente saíram;
    apenas as marcadas como Corrigida são removidas da versão vigente.
    Se todo o lote foi corrigido, mantém o documento identificado como anulado.
    O serviço preserva as versões antes e depois desta atualização.
    """
    if not documento_id:
        return
    if isinstance(lote_id, str) and lote_id.startswith("single-"):
        try:
            mov_id = int(lote_id.split("-", 1)[1])
        except (ValueError, IndexError):
            movs = []
        else:
            movs = conn.execute(
                "SELECT * FROM movimentacoes WHERE id=? AND (status IS NULL OR status!='Corrigida')",
                (mov_id,),
            ).fetchall()
    else:
        movs = conn.execute(
            "SELECT * FROM movimentacoes WHERE lote_id=? AND (status IS NULL OR status!='Corrigida') ORDER BY id",
            (lote_id,),
        ).fetchall()
    if not movs:
        conn.execute("UPDATE documentos_retirada SET situacao='Anulado' WHERE id=?", (documento_id,))
        return
    itens = [{"ferramenta_id": m["ferramenta_id"],
              "label": m["ferramenta_desc"] or "",
              "origem": m["origem"] or ""} for m in movs]
    labels = ", ".join(i["label"] for i in itens if i["label"])
    mov0 = movs[0]
    conn.execute(
        "UPDATE documentos_retirada SET movimentacao_id=?, ferramenta_label=?, origem=?,"
        " destino=?, responsavel=?, data=?, data_retorno_prev=?, motivo=?,"
        " itens_json=?, mov_ids_json=?, situacao='Vigente' WHERE id=?",
        (mov0["id"], labels, mov0["origem"] or "", mov0["destino"] or "",
         mov0["responsavel_nome"] or "", mov0["data"] or "",
         mov0["data_retorno"] or "", mov0["motivo"] or "",
         _json.dumps(itens, ensure_ascii=False),
         _json.dumps([m["id"] for m in movs]), documento_id),
    )

def editar_lote(conn, lote_id, adicionar=None, corrigir=None, quem="", **opcoes):
    from services.movimentacoes import editar_lote as editar
    return editar(conn, lote_id, adicionar=adicionar, corrigir=corrigir, quem=quem, **opcoes)


def get_pendencias_ferramentas(conn):
    """IDs de ferramentas com movimentação ativa marcada 'não devolvida'.
    Usado para sinalizar pendência na lista de ferramentas (filtro Em Uso)."""
    rows = conn.execute(
        "SELECT DISTINCT ferramenta_id FROM movimentacoes "
        "WHERE status='Ativa' AND nao_devolvida=1 AND ferramenta_id IS NOT NULL"
    ).fetchall()
    return {r[0] for r in rows}

def marcar_nao_devolvida(conn, mov_id, valor=True, **opcoes):
    from services.movimentacoes import marcar_pendencia
    from services.transacoes import transacao
    with transacao(conn):
        mov = conn.execute('SELECT ferramenta_id FROM movimentacoes WHERE id=?', (mov_id,)).fetchone()
        if not mov:
            return False
        return marcar_pendencia(conn, mov['ferramenta_id'], valor, mov_id=mov_id, **opcoes)


def marcar_nao_devolvida_ferramenta(conn, ferramenta_id, valor=True, **opcoes):
    from services.movimentacoes import marcar_pendencia
    return marcar_pendencia(conn, ferramenta_id, valor, **opcoes)

# ── KITS ──────────────────────────────────────────────────────
def get_kits(conn):
    kits = rows_to_dict(conn.execute("SELECT * FROM kits ORDER BY id").fetchall())
    # 1 query p/ todos os itens + agrupa em memória (evita N+1)
    itens_map = {}
    for it in rows_to_dict(conn.execute("SELECT * FROM kit_itens ORDER BY id").fetchall()):
        itens_map.setdefault(it["kit_id"], []).append(it)
    for k in kits:
        k["itens"] = itens_map.get(k["id"], [])
    return kits

def get_kit(conn, id_):
    row = conn.execute("SELECT * FROM kits WHERE id=?", (id_,)).fetchone()
    if not row: return {}
    k = dict(row)
    k["itens"] = rows_to_dict(conn.execute("SELECT * FROM kit_itens WHERE kit_id=?", (id_,)).fetchall())
    return k

def insert_kit(conn, d, itens, chave=None):
    from services.kits import criar
    return criar(conn, d, itens, chave=chave)

def get_kit_itens(conn, kit_id):
    return rows_to_dict(conn.execute("SELECT * FROM kit_itens WHERE kit_id=?", (kit_id,)).fetchall())

# ── KIT LOCAÇÃO (retiradas múltiplas + devolução tolerante) ───────
SCORE_PENALTY_PER_KIT_LOSS = 3  # -3 pontos por item perdido/quebrado/faltante em kit

def retirar_kit(conn, kit_id, responsavel_id, responsavel_nome, retirado_por, obra_id=None):
    from services.kits import retirar
    return retirar(conn, kit_id, responsavel_id, responsavel_nome, retirado_por, obra_id)


def get_kit_retiradas(conn, status=None):
    q = ("SELECT r.*, k.codigo AS kit_codigo FROM kit_retiradas r "
         "LEFT JOIN kits k ON k.id = r.kit_id")
    p = []
    if status:
        q += " WHERE r.status=?"; p.append(status)
    q += " ORDER BY r.id DESC"
    rows = rows_to_dict(conn.execute(q, p).fetchall())
    for r in rows:
        r["itens"]  = _safe_json_loads(r.get("itens_json"))
        r["faltou"] = _safe_json_loads(r.get("faltou_estoque_json"))
        r["devolucao"] = _safe_json_loads(r.get("devolucao_json"))
    return rows

def get_kit_retirada(conn, id_):
    r = conn.execute("SELECT * FROM kit_retiradas WHERE id=?", (id_,)).fetchone()
    if not r:
        return {}
    d = dict(r)
    d["itens"]     = _safe_json_loads(d.get("itens_json"))
    d["faltou"]    = _safe_json_loads(d.get("faltou_estoque_json"))
    d["devolucao"] = _safe_json_loads(d.get("devolucao_json"))
    return d

def _agrupa_itens_por_id(itens):
    """Agrupa itens de uma retirada por item_id, somando quantidade — para a tela
    de devolução exibir/processar UM campo por item de estoque. Sem isto, um kit
    com o mesmo item_id em 2 linhas renderiza 2 campos de mesmo nome e só o 1º é
    lido (crédito de devolução pela metade). Itens avulsos (item_id None) ficam
    separados, um por linha (não há id para agrupar)."""
    agrupado, por_id = [], {}
    for index, it in enumerate(itens or []):
        iid = it.get("item_id")
        qtd = _safe_float(it.get("quantidade")) or 0.0
        if iid is None:
            agrupado.append({**it, "quantidade": qtd, "item_ref": it.get("item_ref", f"avulso_{index}")})
            continue
        if iid in por_id:
            por_id[iid]["quantidade"] += qtd
        else:
            novo = {**it, "item_id": iid, "quantidade": qtd}
            por_id[iid] = novo
            agrupado.append(novo)
    return agrupado

def _sanitiza_devolucao_kit(retirada, devolucao_itens):
    from services.kits import conferir_devolucao
    return conferir_devolucao(retirada, devolucao_itens)


def _reentra_estoque_devolucao(conn, retirada, devolucao_itens, devolvido_por):
    """Reentra no estoque apenas qtd_ok de cada item ('Usados'). Não commita
    (o caller agrupa numa única transação)."""
    for it in devolucao_itens:
        qtd_ok = _safe_float(it.get("qtd_ok")) or 0
        if qtd_ok > 0 and it.get("item_id"):
            ok, msg = registrar_entrada_estoque(
                conn, it["item_id"], qtd_ok,
                "Devolução Kit", f"Kit {retirada.get('kit_nome','')} (Usados)", devolvido_por,
                commit=False, kit_retirada_id=retirada['id']
            )
            # Bloquear e avisar: se a reposição falha (ex.: item excluído do estoque),
            # levanta — o caller faz rollback e nada é marcado como devolvido.
            if not ok:
                raise ValidationError(
                    f"Não foi possível repor '{it.get('item_nome','item')}' ao estoque: {msg}"
                )

def _update_status_condicional(conn, sql, params, erro_msg):
    """Transição de status atômica e condicional. O `sql` deve trazer um
    WHERE ... AND status=... ; exige que exatamente 1 linha mude. Se não mudou
    (status já alterado por outra ação / duplo-clique), faz rollback e levanta
    ValidationError — evita crédito em dobro (SEC-10). Centraliza o padrão antes
    repetido em registrar/aprovar devolução de kit e conclusão de pedido."""
    cur = conn.execute(sql, params)
    if cur.rowcount != 1:
        conn.rollback()
        raise ValidationError(erro_msg)
    return cur

def registrar_devolucao_kit(conn, retirada_id, devolucao_itens, devolvido_por,
                            aprovado=False, aprovado_por=None):
    from services.kits import devolver
    return devolver(conn, retirada_id, devolucao_itens, devolvido_por,
                    aprovado=aprovado, aprovado_por=aprovado_por)


def aprovar_devolucao_kit(conn, retirada_id, aprovado_por, versao=None):
    from services.kits import aprovar
    return aprovar(conn, retirada_id, aprovado_por, versao=versao)


def get_kit_perdas_por_responsavel(conn):
    """Compatibilidade: subtotal legível; consulte resumo para as pendências."""
    from services.analise_funcionarios import resumo_kits_por_responsavel
    return {rid: s['ocorrencias'] for rid, s in resumo_kits_por_responsavel(conn).items()}

# ── ANÁLISE ───────────────────────────────────────────────────
def get_analise(conn):
    funcs = rows_to_dict(conn.execute(
        "SELECT * FROM funcionarios WHERE excluido_em IS NULL ORDER BY nome"
    ).fetchall())
    # Aggregate directly in SQL — avoids loading all movimentacoes into memory
    stats_rows = conn.execute(
        "SELECT responsavel_id, "
        "COUNT(*) as total, "
        "SUM(CASE WHEN status='Ativa' THEN 1 ELSE 0 END) as ativas, "
        "SUM(CASE WHEN status='Concluída' THEN 1 ELSE 0 END) as concluidas "
        # Corrigida fora: engano corrigido não conta no total do funcionário.
        "FROM movimentacoes WHERE status IS NULL OR status != 'Corrigida' GROUP BY responsavel_id"
    ).fetchall()
    stats = {r["responsavel_id"]: dict(r) for r in stats_rows}
    from services.analise_funcionarios import resumo_kits_por_responsavel
    kits_map = resumo_kits_por_responsavel(conn)
    # Histórico (últimos 20 por responsável) em UMA query com window function, em
    # vez de 1 query por funcionário (N+1 que crescia com o quadro). ROW_NUMBER
    # particiona por responsável e corta em 20; agrupa em memória depois.
    hist_map = {}
    try:
        rows_hist = conn.execute(
            "SELECT * FROM (SELECT *, ROW_NUMBER() OVER "
            "(PARTITION BY responsavel_id ORDER BY id DESC) AS _rn FROM movimentacoes "
            "WHERE status IS NULL OR status != 'Corrigida') WHERE _rn <= 20 ORDER BY id DESC"
        ).fetchall()
        for m in rows_hist:
            d = dict(m); d.pop("_rn", None)
            hist_map.setdefault(d["responsavel_id"], []).append(d)
    except sqlite3.OperationalError:
        # SQLite < 3.25 não tem window function → cai no modo por-funcionário
        # (mais round-trips, mas roda em qualquer versão). Fail-safe de deploy.
        for f in funcs:
            hist_map[f["id"]] = rows_to_dict(conn.execute(
                "SELECT * FROM movimentacoes WHERE responsavel_id=? AND (status IS NULL OR status != 'Corrigida')"
                " ORDER BY id DESC LIMIT 20", (f["id"],)).fetchall())
    result = []
    for f in funcs:
        s          = stats.get(f["id"], {"total": 0, "ativas": 0, "concluidas": 0})
        total      = s["total"]
        ativas     = s["ativas"]
        concluidas = s["concluidas"]
        kits = kits_map.get(f['id'], {'ocorrencias': 0, 'a_conferir': 0,
            'aguardando_aprovacao': 0, 'em_campo': 0, 'devolvidos': 0})
        perdas_kit = kits['ocorrencias']
        base       = 100 - ativas * SCORE_PENALTY_PER_ACTIVE_MOV - perdas_kit * SCORE_PENALTY_PER_KIT_LOSS
        score      = max(0, base) if (total > 0 or perdas_kit > 0) else 100
        result.append({"funcionario": f, "total": total, "ativas": ativas,
                       "concluidas": concluidas, "a_conferir": total - ativas - concluidas,
                       "perdas_kit": perdas_kit, "kits": kits,
                       "score": score, "historico": hist_map.get(f["id"], [])})
    result.sort(key=lambda x: x["score"], reverse=True)
    return result

# ── SEED DEMO ─────────────────────────────────────────────────
def _seed_demo(conn):
    if conn.execute("SELECT COUNT(*) FROM funcionarios").fetchone()[0] > 0: return
    c = conn.cursor()
    c.executemany("INSERT INTO funcionarios (nome,funcao,telefone,email,status,data_admissao,observacoes) VALUES (?,?,?,?,?,?,?)", [
        ("João Silva","Encarregado","(11) 99999-1111","joao@sp.com","Ativo","2020-03-15","Encarregado geral"),
        ("Carlos Mendes","Pintor","(11) 99999-2222","","Ativo","2021-06-01",""),
        ("Pedro Costa","Pintor","(11) 99999-3333","","Ativo","2022-01-10",""),
        ("Ana Ferreira","Auxiliar de Pintura","(11) 99999-4444","","Ativo","2022-08-20",""),
        ("Marcos Oliveira","Motorista","(11) 99999-5555","","Ativo","2021-03-05",""),
        ("Lucia Souza","Administrativo","(11) 99999-6666","lucia@sp.com","Ativo","2019-11-01",""),
        ("Rafael Lima","Pintor","(11) 99999-7777","","Férias","2023-04-12",""),
        ("Sandra Reis","Auxiliar de Pintura","(11) 99999-8888","","Inativo","2020-07-15",""),
    ])
    c.executemany("INSERT INTO obras (nome,cliente,endereco,status,data_inicio,data_fim,valor,equipe,observacoes) VALUES (?,?,?,?,?,?,?,?,?)", [
        ("Residência Acácias","Família Pereira","Rua das Acácias, 123 - SP","Em Andamento","2026-04-10","2026-05-30",8500.00,"João Silva, Carlos Mendes","Pintura interna completa"),
        ("Edifício Paulista","Condomínio Paulista","Av. Paulista, 1000 - SP","Em Andamento","2026-03-20","2026-06-15",32000.00,"João Silva, Pedro Costa","Fachada + garagem"),
        ("Residência Jardim América","Dr. Augusto Neves","Al. Santos, 55 - SP","Em Andamento","2026-04-25","2026-05-20",6200.00,"Pedro Costa, Ana Ferreira","Textura e pintura"),
        ("Galpão Industrial Norte","Metalúrgica ABC","Rodovia Norte km5","Orçamento","2026-06-01","",18000.00,"","Aguardando aprovação"),
        ("Escola Municipal","Prefeitura SP","Rua Escolar, 10","Concluída","2026-02-01","2026-03-15",22000.00,"João Silva, Carlos Mendes",""),
        ("Apartamento Vila Madalena","Sr. Figueiredo","R. Girassol, 300","Concluída","2026-01-10","2026-02-05",4800.00,"Pedro Costa",""),
        ("Loja Shopping Morumbi","Fashion Store","Shopping Morumbi","Cancelada","2026-03-01","",9500.00,"","Cliente desistiu"),
    ])
    ferramentas = [
        ("Lixadeira Elétrica",1,"Disponível","Depósito",None,"",""),
        ("Lixadeira Elétrica",2,"Em Uso","Residência Acácias",2,"Carlos Mendes",""),
        ("Lixadeira Elétrica",3,"Manutenção","Oficina",None,"","Motor com problema"),
        ("Lixadeira Elétrica",4,"Disponível","Depósito",None,"","Nova"),
        ("Esmerilhadeira",1,"Disponível","Depósito",None,"","Revisada 04/2026"),
        ("Esmerilhadeira",2,"Em Uso","Edifício Paulista",3,"Pedro Costa",""),
        ("Compressor de Ar",1,"Disponível","Depósito",None,"","Revisado 04/2026"),
        ("Compressor de Ar",2,"Em Uso","Residência Jardim América",3,"Pedro Costa",""),
        ("Furadeira",1,"Disponível","Depósito",None,"",""),
        ("Furadeira",2,"Em Uso","Residência Acácias",2,"Carlos Mendes",""),
        ("Soprador Térmico",1,"Disponível","Depósito",None,"",""),
        ("Pistola Elétrica",1,"Disponível","Depósito",None,"",""),
        ("Airless",1,"Em Uso","Edifício Paulista",1,"João Silva","Mangueira 30m"),
        ("Projetora de Textura",1,"Disponível","Depósito",None,"",""),
        ("Batedor de Tinta",1,"Disponível","Depósito",None,"",""),
        ("Rompedor",1,"Disponível","Depósito",None,"",""),
        ("Refletor",1,"Em Uso","Edifício Paulista",1,"João Silva",""),
        ("Refletor",2,"Em Uso","Residência Jardim América",3,"Pedro Costa",""),
        ("Aspirador Industrial",1,"Disponível","Depósito",None,"",""),
        ("Bateria (Conjunto)",1,"Disponível","Depósito",None,"","Par 18V"),
        ("Bateria (Conjunto)",2,"Em Uso","Residência Acácias",2,"Carlos Mendes",""),
        ("Carregador de Bateria",1,"Disponível","Depósito",None,"",""),
        ("Extensão 30m",1,"Em Uso","Edifício Paulista",1,"João Silva",""),
        ("Extensão 30m",2,"Disponível","Depósito",None,"",""),
        ("Lixadeira de Teto",1,"Disponível","Depósito",None,"","Telescópica"),
        ("Lixadeira de Piso",1,"Disponível","Depósito",None,"",""),
        ("Escada Alumínio 6m",1,"Em Uso","Residência Acácias",2,"Carlos Mendes",""),
        ("Escada Alumínio 6m",2,"Disponível","Depósito",None,"",""),
        ("Escada Fibra 3m",1,"Disponível","Depósito",None,"",""),
        ("Andaime Tubular 2m",1,"Em Uso","Edifício Paulista",1,"João Silva","Verificar parafusos"),
        ("Andaime Tubular 2m",2,"Disponível","Depósito",None,"",""),
    ]
    for t in ferramentas:
        c.execute("INSERT INTO ferramentas (tipo,numero_tipo,status,local,responsavel_id,responsavel_nome,observacoes,data_cadastro) VALUES (?,?,?,?,?,?,?,?)",
            (t[0],t[1],t[2],t[3],t[4],t[5],t[6],"2026-01-01"))
    esm1 = c.execute("SELECT id FROM ferramentas WHERE tipo='Esmerilhadeira' AND numero_tipo=1").fetchone()
    esm2 = c.execute("SELECT id FROM ferramentas WHERE tipo='Esmerilhadeira' AND numero_tipo=2").fetchone()
    comp = c.execute("SELECT id FROM ferramentas WHERE tipo='Compressor de Ar' AND numero_tipo=1").fetchone()
    if esm1:
        c.executemany("INSERT INTO componentes (ferramenta_id,nome,status,quantidade,observacoes) VALUES (?,?,?,?,?)", [
            (esm1[0],"Polca Lateral","OK",2,"Par completo"),(esm1[0],'Punhal (Empunhadura)',"OK",1,""),
            (esm1[0],'Disco de Desbaste 4½"',"Desgastado",1,"Trocar em breve"),(esm1[0],"Protetor de Disco","OK",1,""),])
    if esm2:
        c.executemany("INSERT INTO componentes (ferramenta_id,nome,status,quantidade,observacoes) VALUES (?,?,?,?,?)", [
            (esm2[0],"Polca Lateral","OK",2,""),(esm2[0],'Punhal (Empunhadura)',"OK",1,""),
            (esm2[0],'Disco de Corte 4½"',"OK",1,"Novo"),(esm2[0],"Protetor de Disco","OK",1,""),])
    if comp:
        c.executemany("INSERT INTO componentes (ferramenta_id,nome,status,quantidade,observacoes) VALUES (?,?,?,?,?)", [
            (comp[0],"Mangueira 10m","OK",1,""),(comp[0],"Bico Soprador","OK",1,""),(comp[0],"Manômetro","OK",1,"Calibrado"),])
    c.executemany("INSERT INTO estoque (produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor,observacoes) VALUES (?,?,?,?,?,?,?,?)", [
        ("Tinta Látex Branca 18L","Tinta","Litros",54,36,189.90,"Suvinil",""),
        ("Tinta Acrílica Azul Céu 3.6L","Tinta","Litros",12,6,89.50,"Coral",""),
        ("Tinta Acrílica Cinza 18L","Tinta","Litros",6,18,195.00,"Suvinil",""),
        ("Massa Corrida PVA 25kg","Massa Corrida","Kg",150,50,79.90,"Quartzolit",""),
        ("Primer Selador 18L","Primer","Litros",36,18,145.00,"Coral",""),
        ("Lixa Grão 80 (pct 50un)","Lixa","Pacote",4,5,38.00,"Norton",""),
        ("Lixa Grão 120 (pct 50un)","Lixa","Pacote",6,5,42.00,"Norton",""),
        ("Solvente Aguarrás 5L","Solvente","Litros",30,10,28.00,"Dist. ABC",""),
        ("Fita Crepe 48mm (rolo)","Material","UN",40,20,4.50,"Dist. ABC",""),
        ("Capacete de Segurança","EPI","UN",8,5,35.00,"EPI Brasil",""),
        ("Luva Nitrílica (par)","EPI","Par",60,30,8.00,"EPI Brasil",""),
        ("Óculos de Proteção","EPI","UN",3,5,22.00,"EPI Brasil",""),
        ("Lona Plástica 4x6m","Material","UN",12,6,45.00,"Dist. ABC",""),
        ("Cumbuca Plástica 10L","Material","UN",20,10,12.50,"Dist. ABC",""),
        ("Cumbuca Plástica 5L","Material","UN",25,10,8.90,"Dist. ABC",""),
    ])
    conn.commit()

# ── HELPERS ──────────────────────────────────────────────────────
def _now():
    return agora_br().isoformat(timespec='seconds')

def _safe_float(value, default=0.0):
    # SEC-19: rejeita não-finito (inf/nan, ex.: '1e999') devolvendo o default —
    # espelha helpers._safe_float. Sem isso, a edição direta de estoque gravava
    # inf/nan e quebrava valor_total na tela toda.
    return numero_seguro(value, default)

def _safe_qty(value, default=0.0):
    """Quantidade saneada: finita e dentro de [0, 1_000_000]. Chokepoint único
    de domínio de quantidade no caminho de CRUD de estoque (SEC-19)."""
    q = _safe_float(value, default)
    if q < 0:
        q = 0.0
    return min(q, 1_000_000.0)

def _hash_pwd(password, salt=None):
    if not salt:
        salt = secrets.token_hex(32)
    h = hashlib.pbkdf2_hmac(HASH_ALGORITHM, password.encode(), salt.encode(), HASH_ITERATIONS)
    return h.hex(), salt

def _seed_admin(conn):
    exists = conn.execute("SELECT id FROM usuarios WHERE username='admin'").fetchone()
    if not exists:
        pwd = os.environ.get('ADMIN_PASSWORD') or secrets.token_urlsafe(12)
        h, s = _hash_pwd(pwd)
        conn.execute(
            "INSERT INTO usuarios (username,nome,senha_hash,salt,role,ativo,"
            "perm_ferramentas,perm_movimentacoes,perm_kits,perm_estoque,perm_obras,"
            "perm_funcionarios,perm_relatorios,perm_configuracoes,perm_cadastros,created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("admin","Administrador",h,s,"admin",1,1,1,1,1,1,1,1,1,1,_now())
        )
        conn.commit()
        if not os.environ.get('ADMIN_PASSWORD'):
            print("\n" + "="*52)
            print("  PRIMEIRO ACESSO: SENHA GERADA AUTOMATICAMENTE")
            print(f"  Usuário : admin")
            print(f"  Senha   : {pwd}")
            print("  Altere após o primeiro login!")
            print("="*52 + "\n")
    # Seed default ferramenta categories if table is empty
    if conn.execute("SELECT COUNT(*) FROM categorias_ferramenta").fetchone()[0] == 0:
        categorias_default = [
            "Lixadeira Elétrica","Esmerilhadeira","Compressor de Ar","Furadeira",
            "Soprador Térmico","Pistola Elétrica","Airless","Projetora de Textura",
            "Batedor de Tinta","Rompedor","Refletor","Aspirador Industrial",
            "Bateria (Conjunto)","Carregador de Bateria","Extensão 30m",
            "Lixadeira de Teto","Lixadeira de Piso","Escada Alumínio 6m",
            "Escada Fibra 3m","Andaime Tubular 2m",
        ]
        conn.executemany("INSERT OR IGNORE INTO categorias_ferramenta (nome) VALUES (?)",
                         [(c,) for c in categorias_default])
        conn.commit()

# ── USUARIOS ─────────────────────────────────────────────────────
def get_usuarios(conn):
    # Exclui senha_hash e salt — campos sensíveis não devem ir ao template
    return rows_to_dict(conn.execute(
        "SELECT id, username, nome, role, ativo, perm_ferramentas, perm_movimentacoes, "
        "perm_kits, perm_estoque, perm_obras, perm_funcionarios, perm_relatorios, "
        "perm_configuracoes, perm_cadastros, perm_visualizacao, perm_diario, funcionario_id, "
        "created_at, last_login, permissoes_json "
        "FROM usuarios ORDER BY nome"
    ).fetchall())

def get_usuario_id(conn, id_):
    r = conn.execute(
        "SELECT id, username, nome, role, ativo, perm_ferramentas, perm_movimentacoes, "
        "perm_kits, perm_estoque, perm_obras, perm_funcionarios, perm_relatorios, "
        "perm_configuracoes, perm_cadastros, perm_visualizacao, perm_diario, funcionario_id, "
        "created_at, last_login, permissoes_json "
        "FROM usuarios WHERE id=?", (id_,)
    ).fetchone()
    return dict(r) if r else {}

def get_usuario_by_username(conn, username):
    r = conn.execute("SELECT * FROM usuarios WHERE username=? AND ativo=1", (username,)).fetchone()
    return dict(r) if r else {}

def insert_usuario(conn, d, *, chave=None, quem=""):
    from services.usuarios import criar
    return criar(conn, d, chave=chave, quem=quem)


def update_usuario(conn, id_, d, *, versao=None, quem="", manter_sessao=None):
    from services.usuarios import editar
    return editar(conn, id_, d, versao=versao, quem=quem, manter_sessao=manter_sessao)


def delete_usuario(conn, id_):
    from services.usuarios import excluir
    return excluir(conn, id_)


def update_last_login(conn, id_):
    conn.execute("UPDATE usuarios SET last_login=? WHERE id=?", (_now(), id_))
    conn.commit()

def verify_usuario(conn, username, password):
    u = get_usuario_by_username(conn, username.lower().strip())
    if not u:
        # Roda um hash dummy mesmo quando o usuario nao existe, para que o
        # tempo de resposta nao revele username valido vs invalido.
        _hash_pwd(password or "x", "0"*64)
        return None
    h, _ = _hash_pwd(password, u["salt"])
    return u if hmac.compare_digest(h, u["senha_hash"]) else None

# ── LOGIN SEGURANÇA ───────────────────────────────────────────────
def log_attempt(conn, username, ip, sucesso):
    conn.execute("INSERT INTO login_attempts (username,ip,sucesso,timestamp) VALUES (?,?,?,?)",
                 (username, ip, int(sucesso), _now()))
    conn.commit()

def count_failures(conn, username, ip, minutes=LOGIN_FAILURE_WINDOW_MINUTES):
    cutoff = (agora_br() - datetime.timedelta(minutes=minutes)).isoformat()
    r = conn.execute(
        "SELECT COUNT(*) FROM login_attempts "
        "WHERE username=? AND ip=? AND sucesso=0 AND timestamp>?",
        (username, ip, cutoff)
    ).fetchone()
    return r[0] if r else 0

def count_failures_by_ip(conn, ip, minutes=LOGIN_FAILURE_WINDOW_MINUTES):
    cutoff = (agora_br() - datetime.timedelta(minutes=minutes)).isoformat()
    r = conn.execute(
        "SELECT COUNT(*) FROM login_attempts WHERE ip=? AND sucesso=0 AND timestamp>?",
        (ip, cutoff)
    ).fetchone()
    return r[0] if r else 0

def prune_login_attempts(conn, days=7):
    """Remove tentativas de login mais velhas que `days`. O lockout é de 30min,
    então nada além de alguns dias tem valor — impede a tabela (varrida a cada
    login por count_failures) de crescer sem teto. Chamada na manutenção do app."""
    cutoff = (agora_br() - datetime.timedelta(days=days)).isoformat()
    cur = conn.execute("DELETE FROM login_attempts WHERE timestamp < ?", (cutoff,))
    conn.commit()
    return cur.rowcount or 0

def log_access(conn, usuario_id, username, acao, ip):
    conn.execute("INSERT INTO access_log (usuario_id,username,acao,ip,timestamp) VALUES (?,?,?,?,?)",
                 (usuario_id, username, acao, ip, _now()))
    conn.commit()

def get_access_log(conn, limit=100):
    # ORDER BY id (PK autoincrement ≈ cronológico) em vez de timestamp: mesma
    # ordem, mas usa o índice da PK e evita o sort de uma tabela sem índice em
    # timestamp que só cresce (access_log é trilha de auditoria, nunca podada).
    return rows_to_dict(conn.execute(
        "SELECT * FROM access_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall())

# ── USER SESSIONS (presença online + force disconnect) ────────────
def create_user_session(conn, user_id, ip, user_agent):
    """Cria nova sessão. Retorna token único (40 chars hex)."""
    token = secrets.token_hex(20)  # 40 chars hex
    now   = _now()
    conn.execute(
        "INSERT INTO user_sessions (user_id, session_token, ip, user_agent, created_at, last_seen)"
        " VALUES (?,?,?,?,?,?)",
        (user_id, token, ip or "", (user_agent or "")[:200], now, now)
    )
    conn.commit()
    return token

def update_session_heartbeat(conn, token):
    """Atualiza last_seen para now(). Idempotente."""
    if not token:
        return
    conn.execute(
        "UPDATE user_sessions SET last_seen=? WHERE session_token=?",
        (_now(), token)
    )
    conn.commit()

def delete_session(conn, token):
    """Remove sessão pelo token (logout normal)."""
    if not token:
        return
    conn.execute("DELETE FROM user_sessions WHERE session_token=?", (token,))
    conn.commit()

def delete_sessions_by_user(conn, user_id):
    """Encerra TODAS as sessões de um usuário (SEC-06: ao desativar/rebaixar/excluir
    a conta, as sessões abertas devem cair no próximo request)."""
    if not user_id:
        return
    conn.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
    conn.commit()

def delete_session_by_id(conn, session_id, owner_user_id=None):
    """Remove sessão pelo id.
    Se owner_user_id passado, só apaga se for do dono (user encerra própria sessão).
    Se None, admin pode encerrar qualquer (rota /admin/sessoes/encerrar).
    Retorna True se removeu.
    """
    if owner_user_id is None:
        cur = conn.execute("DELETE FROM user_sessions WHERE id=?", (session_id,))
    else:
        cur = conn.execute(
            "DELETE FROM user_sessions WHERE id=? AND user_id=?",
            (session_id, owner_user_id)
        )
    conn.commit()
    return cur.rowcount > 0

def get_session_by_token(conn, token):
    """Retorna row da sessão ou None."""
    if not token:
        return None
    r = conn.execute(
        "SELECT * FROM user_sessions WHERE session_token=?", (token,)
    ).fetchone()
    return dict(r) if r else None

def get_all_sessions_with_user(conn, limit=100):
    """Todas sessões (até limit), incluindo dados do usuário. Mais recente primeiro."""
    return rows_to_dict(conn.execute(
        "SELECT s.*, u.nome AS user_nome, u.username AS user_username "
        "FROM user_sessions s "
        "LEFT JOIN usuarios u ON u.id = s.user_id "
        "ORDER BY s.last_seen DESC LIMIT ?",
        (limit,)
    ).fetchall())

def get_online_user_ids(conn, minutes=5):
    """Set de user_ids com pelo menos uma sessão ativa nos últimos N minutos."""
    cutoff = (agora_br() - datetime.timedelta(minutes=minutes)).isoformat(timespec='seconds')
    rows = conn.execute(
        "SELECT DISTINCT user_id FROM user_sessions WHERE last_seen >= ?",
        (cutoff,)
    ).fetchall()
    return {r["user_id"] for r in rows}

def cleanup_stale_sessions(conn, minutes=60):
    """Remove sessões inativas há mais de N minutos. Retorna nº removidas."""
    cutoff = (agora_br() - datetime.timedelta(minutes=minutes)).isoformat(timespec='seconds')
    cur = conn.execute("DELETE FROM user_sessions WHERE last_seen < ?", (cutoff,))
    conn.commit()
    return cur.rowcount or 0

# ── DOCUMENTOS DE RETIRADA ────────────────────────────────────────
def _next_doc_num(conn):
    year = agora_br().year
    # Usa MAX do sufixo numérico (não COUNT) para evitar colisões ao excluir docs
    r = conn.execute(
        "SELECT MAX(CAST(SUBSTR(numero, ?) AS INTEGER)) FROM documentos_retirada WHERE numero LIKE ?",
        (len(f"RET-{year}-") + 1, f"RET-{year}-%")
    ).fetchone()
    n = (r[0] or 0) + 1
    return f"RET-{year}-{n:04d}"

def _doc_dict(r):
    """Row → dict com itens/mov_ids parseados (retrocompat: docs antigos sem JSON)."""
    if not r:
        return {}
    d = dict(r)
    d["itens"]   = _safe_json_loads(d.get("itens_json"))
    d["mov_ids"] = _safe_json_loads(d.get("mov_ids_json"))
    return d

def create_documento_retirada(conn, mov_ids, emitido_por, commit=True):
    from services.transacoes import transacao
    with transacao(conn, commit=commit):
        return _create_documento_retirada(conn, mov_ids, emitido_por)


def _create_documento_retirada(conn, mov_ids, emitido_por):
    """Cria 1 documento para uma retirada de 1+ movimentações.

    mov_ids: int (legado, 1 movimentação) ou list[int] (grupo).
    Retorna o número do documento (ou existente, se já emitido p/ a 1ª mov).
    """
    if isinstance(mov_ids, int):
        mov_ids = [mov_ids]
    mov_ids = list(dict.fromkeys(mov_ids))
    movs = []
    for mid in mov_ids:
        mov = conn.execute("SELECT * FROM movimentacoes WHERE id=?", (mid,)).fetchone()
        if mov:
            movs.append(mov)
    if not movs:
        return None
    if len(movs) != len(mov_ids):
        raise ValidationError('O comprovante contém uma movimentação inexistente.')
    docs = [get_documento_retirada(conn, mov['id']) for mov in movs]
    if any(docs):
        if all(docs) and len({doc['id'] for doc in docs}) == 1:
            return docs[0]['numero']
        raise ValidationError('As movimentações já possuem comprovantes diferentes ou parcialmente emitidos. Confira os documentos existentes.')
    campos = ('destino', 'responsavel_id', 'responsavel_nome', 'data', 'data_retorno', 'motivo')
    if any(any(mov[campo] != movs[0][campo] for campo in campos) for mov in movs):
        raise ValidationError('Um comprovante deve reunir movimentações do mesmo responsável, destino e período.')
    first_id = movs[0]['id']
    itens = [{"ferramenta_id": m["ferramenta_id"], "label": m["ferramenta_desc"] or "",
              "origem": m["origem"] or ""} for m in movs]
    labels = ", ".join(it["label"] for it in itens if it["label"])
    mov0 = movs[0]
    num = _next_doc_num(conn)
    conn.execute(
        "INSERT INTO documentos_retirada (numero,movimentacao_id,ferramenta_label,origem,destino,"
        "responsavel,data,data_retorno_prev,motivo,emitido_por,timestamp,itens_json,mov_ids_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (num, first_id, labels, mov0["origem"], mov0["destino"],
         mov0["responsavel_nome"], mov0["data"], mov0["data_retorno"] or "", mov0["motivo"] or "",
         emitido_por, _now(), _json.dumps(itens, ensure_ascii=False),
         _json.dumps([m["id"] for m in movs]))
    )
    return num

def get_documento_retirada(conn, mov_id, revisao=None):
    r = conn.execute("SELECT * FROM documentos_retirada WHERE movimentacao_id=?", (mov_id,)).fetchone()
    if not r:
        # mov pode ser membro do grupo (não a primeira) — busca via mov_ids_json
        r = conn.execute(
            "SELECT * FROM documentos_retirada WHERE mov_ids_json IS NOT NULL AND EXISTS "
            "(SELECT 1 FROM json_each(documentos_retirada.mov_ids_json) WHERE value=?)",
            (mov_id,)).fetchone()
    if not r:
        r = conn.execute('''SELECT d.* FROM documentos_retirada d
            JOIN documento_retirada_revisoes h ON h.documento_id=d.id
            WHERE json_extract(h.snapshot_json,'$.movimentacao_id')=? OR EXISTS
            (SELECT 1 FROM json_each(json_extract(h.snapshot_json,'$.mov_ids_json')) WHERE value=?)
            ORDER BY h.versao DESC LIMIT 1''', (mov_id, mov_id)).fetchone()
    if not r:
        return {}
    atual = dict(r)
    historico = [dict(h) for h in conn.execute('''SELECT versao,criado_em,usuario,justificativa
        FROM documento_retirada_revisoes WHERE documento_id=? ORDER BY versao DESC''', (r['id'],))]
    if revisao is not None and revisao != atual['versao']:
        anterior = conn.execute('''SELECT snapshot_json FROM documento_retirada_revisoes
            WHERE documento_id=? AND versao=?''', (r['id'], revisao)).fetchone()
        if not anterior:
            return {}
        r = _json.loads(anterior['snapshot_json'])
    doc = _doc_dict(r)
    doc.update(versao_atual=atual['versao'], situacao_atual=atual['situacao'],
               historico=historico, versao_historica=doc['versao'] != atual['versao'])
    return doc

def movimentos_com_documento(conn, mov_ids):
    """Somente vínculos necessários à lista, sem carregar conteúdo de comprovantes."""
    ids = sorted(set(mov_ids))
    encontrados = set()
    for inicio in range(0, len(ids), 400):
        bloco = ids[inicio:inicio + 400]
        placeholders = ','.join('?' for _ in bloco)
        # JSON legado ausente/ilegível usa o vínculo principal. Objetos e
        # valores escalares também não constituem uma lista de movimentos.
        rows = conn.execute(f"""
            WITH documentos AS (
                SELECT movimentacao_id,
                       CASE WHEN json_valid(mov_ids_json)
                            THEN CASE WHEN json_type(mov_ids_json)='array'
                                      THEN mov_ids_json ELSE '[]' END
                            ELSE '[]' END AS ids
                FROM documentos_retirada
            )
            SELECT movimentacao_id AS mov_id FROM documentos
            WHERE json_array_length(ids)=0 AND movimentacao_id IN ({placeholders})
            UNION
            SELECT j.value AS mov_id FROM documentos d, json_each(d.ids) j
            WHERE j.type='integer' AND j.value IN ({placeholders})
        """, bloco + bloco)
        encontrados.update(row['mov_id'] for row in rows)
    return encontrados


def get_documentos_retirada(conn, limit=200, antes=None):
    """Documentos por ordem de emissão, com cursor estável pelo identificador."""
    where, params = '', []
    if antes is not None:
        where = ' WHERE id < ?'
        params.append(antes)
    params.append(-1 if limit is None else limit)
    return [_doc_dict(r) for r in conn.execute(
        'SELECT * FROM documentos_retirada' + where + ' ORDER BY id DESC LIMIT ?', params
    ).fetchall()]

# ── KIT RELATÓRIOS ────────────────────────────────────────────────
def get_relatorio_kit(conn, relatorio_id):
    r = conn.execute("SELECT * FROM kit_relatorios WHERE id=?", (relatorio_id,)).fetchone()
    if not r: return {}
    d = dict(r)
    d["itens"] = _safe_json_loads(d.get("itens_json"))
    return d

def get_relatorios_kit(conn, limit=100):
    rows = rows_to_dict(conn.execute(
        "SELECT * FROM kit_relatorios ORDER BY timestamp DESC LIMIT ?", (limit,)
    ).fetchall())
    for r in rows:
        r["itens"] = _safe_json_loads(r.get("itens_json"))
    return rows

# ── MANUTENCOES ───────────────────────────────────────────────────
def get_manutencoes(conn, ferramenta_id=None, limit=50, status=None):
    """Lista manutenções com indicadores calculados pelo sistema.

    ``dias_em_manutencao`` usa a data real de conclusão quando encerrada e a
    data de hoje quando aberta. ``vezes_manutencao`` considera todo o histórico
    da ferramenta, mesmo quando a listagem está limitada aos registros recentes.
    """
    q = (
        "SELECT m.*, f.tipo as f_tipo, f.numero_tipo as f_num, "
        "(SELECT COUNT(*) FROM manutencoes mx WHERE "
        "COALESCE(mx.ferramenta_ref_id,mx.ferramenta_id)="
        "COALESCE(m.ferramenta_ref_id,m.ferramenta_id)) AS vezes_manutencao "
        "FROM manutencoes m LEFT JOIN ferramentas f ON f.id=m.ferramenta_id"
    )
    where, params = [], []
    if ferramenta_id:
        where.append("m.ferramenta_id=?")
        params.append(ferramenta_id)
    if status:
        where.append("m.status=?")
        params.append(status)
    if where:
        q += " WHERE " + " AND ".join(where)
    q += " ORDER BY m.id DESC"
    if limit is not None:
        q += " LIMIT ?"
        params.append(int(limit))
    rows = rows_to_dict(conn.execute(q, params).fetchall())

    hoje = hoje_br()
    for row in rows:
        try:
            entrada = datetime.date.fromisoformat((row.get("data_entrada") or "")[:10])
            fim_raw = row.get("data_retorno_real") if row.get("status") == "Concluida" else None
            fim = datetime.date.fromisoformat((fim_raw or "")[:10]) if fim_raw else hoje
            row["dias_em_manutencao"] = max(0, (fim - entrada).days)
        except (TypeError, ValueError):
            row["dias_em_manutencao"] = None
        row["atrasada"] = (
            row.get("status") == "Em Manutenção"
            and row.get("dias_em_manutencao") is not None
            and row["dias_em_manutencao"] > 15
        )
    return rows

def get_manutencao(conn, id_):
    rows = rows_to_dict(conn.execute(
        "SELECT m.*, f.tipo AS f_tipo, f.numero_tipo AS f_num, "
        "(SELECT COUNT(*) FROM manutencoes mx WHERE "
        "COALESCE(mx.ferramenta_ref_id,mx.ferramenta_id)="
        "COALESCE(m.ferramenta_ref_id,m.ferramenta_id)) AS vezes_manutencao "
        "FROM manutencoes m LEFT JOIN ferramentas f ON f.id=m.ferramenta_id "
        "WHERE m.id=?", (id_,)
    ).fetchall())
    if not rows:
        return {}
    row = rows[0]
    try:
        entrada = datetime.date.fromisoformat((row.get("data_entrada") or "")[:10])
        fim_raw = row.get("data_retorno_real") if row.get("status") == "Concluida" else None
        fim = datetime.date.fromisoformat((fim_raw or "")[:10]) if fim_raw else hoje_br()
        row["dias_em_manutencao"] = max(0, (fim - entrada).days)
    except (TypeError, ValueError):
        row["dias_em_manutencao"] = None
    row["atrasada"] = (
        row.get("status") == "Em Manutenção"
        and row.get("dias_em_manutencao") is not None
        and row["dias_em_manutencao"] > 15
    )
    return row

def insert_manutencao(conn, d):
    from services.manutencoes import abrir
    return abrir(conn, d)


def concluir_manutencao(conn, id_, d, **kwargs):
    from services.manutencoes import concluir
    return concluir(conn, id_, d, **kwargs)


def get_dashboard_manutencao(conn, year=None):
    """Indicadores financeiros e de reincidência para tomada de decisão."""
    year = int(year or hoje_br().year)
    resumo = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='Em Manutenção' THEN 1 ELSE 0 END) AS abertas, "
        "SUM(CASE WHEN status='Em Manutenção' AND date(data_entrada) < "
        "date(hoje_br(),'-15 days') THEN 1 ELSE 0 END) AS atrasadas, "
        "SUM(CASE WHEN status='Concluida' THEN 1 ELSE 0 END) AS concluidas, "
        "COALESCE(SUM(CASE WHEN status='Concluida' THEN custo ELSE 0 END),0) AS custo_total, "
        "COALESCE(SUM(CASE WHEN status='Concluida' AND strftime('%Y',data_retorno_real)=? "
        "THEN custo ELSE 0 END),0) AS custo_ano, "
        "COALESCE(AVG(CASE WHEN status='Concluida' AND data_entrada IS NOT NULL "
        "AND data_retorno_real IS NOT NULL THEN "
        "julianday(data_retorno_real)-julianday(data_entrada) END),0) AS media_dias "
        "FROM manutencoes", (str(year),)
    ).fetchone()
    ranking = rows_to_dict(conn.execute(
        "SELECT COALESCE(ferramenta_ref_id,ferramenta_id) AS ferramenta_id, "
        "MAX(ferramenta_label) AS ferramenta_label, "
        "COUNT(*) AS vezes_manutencao, "
        "COALESCE(SUM(CASE WHEN status='Concluida' THEN custo ELSE 0 END),0) AS custo_total, "
        "COALESCE(AVG(CASE WHEN status='Concluida' AND data_retorno_real IS NOT NULL "
        "THEN julianday(data_retorno_real)-julianday(data_entrada) END),0) AS media_dias "
        "FROM manutencoes GROUP BY COALESCE(ferramenta_ref_id,ferramenta_id) "
        "ORDER BY vezes_manutencao DESC, custo_total DESC, ferramenta_label LIMIT 5"
    ).fetchall())
    return {
        "total": resumo["total"] or 0,
        "abertas": resumo["abertas"] or 0,
        "atrasadas": resumo["atrasadas"] or 0,
        "concluidas": resumo["concluidas"] or 0,
        "custo_total": resumo["custo_total"] or 0,
        "custo_ano": resumo["custo_ano"] or 0,
        "media_dias": resumo["media_dias"] or 0,
        "ranking": ranking,
    }

def get_ferramenta_historico(conn, ferramenta_id, limit=30):
    movs = rows_to_dict(conn.execute(
        "SELECT id, data as data_ref, destino, responsavel_nome, status, 'Movimentação' as tipo_reg FROM movimentacoes "
        # Corrigida fora: saída removida por engano não suja o histórico de localização.
        "WHERE ferramenta_id=? AND status != 'Corrigida' ORDER BY id DESC LIMIT ?", (ferramenta_id, limit)
    ).fetchall())
    manut = rows_to_dict(conn.execute(
        "SELECT id, data_entrada as data_ref, COALESCE(NULLIF(descricao,''),tipo) as descricao_tipo, responsavel, status, resultado, 'Manutenção' as tipo_reg FROM manutencoes "
        "WHERE ferramenta_id=? ORDER BY id DESC LIMIT ?", (ferramenta_id, limit)
    ).fetchall())
    pecas = rows_to_dict(conn.execute('''SELECT id,criado_em AS data_ref,acao AS tipo_reg,
        local AS destino,motivo AS descricao_tipo,usuario AS responsavel_nome,
        CASE WHEN acao='Destinada para peças' THEN 'Para peças' ELSE 'Manutenção' END AS status
        FROM ferramenta_pecas_eventos WHERE ferramenta_ref_id=? ORDER BY id DESC LIMIT ?''',
        (ferramenta_id,limit)).fetchall())
    combined = sorted(movs + manut + pecas, key=lambda x: x.get("data_ref") or "", reverse=True)[:limit]
    return combined

def get_movimentacoes_por_mes(conn, year=None):
    from services.estatisticas import movimentacoes_mensais
    return movimentacoes_mensais(conn, hoje_br().year if year is None else year)[0]

# ── ESTOQUE MOVIMENTOS ────────────────────────────────────────────
def registrar_saida_estoque(conn, estoque_id, quantidade, origem, referencia, usuario,
                            commit=True, obra_id=None, funcionario_id=None, chave=None,
                            pedido_id=None, pedido_item_id=None, kit_retirada_id=None):
    from services.estoque import movimentar
    return movimentar(conn, estoque_id, quantidade, origem, referencia, usuario,
                      saida=True, commit=commit, obra_id=obra_id, funcionario_id=funcionario_id,
                      chave=chave, pedido_id=pedido_id, pedido_item_id=pedido_item_id, kit_retirada_id=kit_retirada_id)


def registrar_entrada_estoque(conn, estoque_id, quantidade, origem, referencia, usuario,
                              commit=True, chave=None, kit_retirada_id=None):
    from services.estoque import movimentar
    return movimentar(conn, estoque_id, quantidade, origem, referencia, usuario,
                      commit=commit, chave=chave, kit_retirada_id=kit_retirada_id)


# ── CENTRO DE CUSTO (obra) + EPI ──────────────────────────────────
def _obra_id_valida(conn, obra_id):
    """True se obra_id existe na tabela obras."""
    if not obra_id:
        return False
    try:
        oid = int(obra_id)
    except (ValueError, TypeError):
        return False
    return conn.execute("SELECT 1 FROM obras WHERE id=?", (oid,)).fetchone() is not None

def _funcionario_id_valida(conn, funcionario_id):
    """True somente para funcionário ativo e disponível para novas entregas."""
    if not funcionario_id:
        return False
    try:
        fid = int(funcionario_id)
    except (ValueError, TypeError):
        return False
    return conn.execute(
        "SELECT 1 FROM funcionarios WHERE id=? AND status='Ativo' AND excluido_em IS NULL",
        (fid,)
    ).fetchone() is not None

def get_custo_por_obra(conn, inicio='', fim=''):
    from services.custos import por_obra
    return por_obra(conn,inicio,fim)


def get_custo_obra(conn, obra_id, inicio='', fim=''):
    """Saídas de uma obra; unidade histórica não depende do cadastro atual."""
    rows = conn.execute(
        "SELECT m.*, COALESCE(NULLIF(TRIM(m.unidade_snapshot),''),'Não registrada') AS unidade "
        "FROM estoque_movimentos m "
        "WHERE m.obra_id=? AND m.tipo='Saída' ORDER BY m.id DESC",
        (obra_id,)
    ).fetchall()
    from services.custos import conferir_movimento, periodo, no_periodo
    inicio,fim = periodo(inicio,fim)
    return [conferir_movimento(r) for r in rows if no_periodo(r['timestamp'],inicio,fim)]

def get_epi_entregas(conn, funcionario_id=None):
    """Entregas de EPI, inclusive de funcionário desligado em retenção.
    Se funcionario_id dado, filtra por ele (ficha individual NR-6)."""
    q = ("SELECT m.*, "
         "COALESCE(NULLIF(m.funcionario_nome,''),f.nome) AS funcionario_nome_exibicao, "
         "COALESCE(NULLIF(m.funcionario_funcao,''),f.funcao) AS funcionario_funcao_exibicao, "
         "COALESCE(NULLIF(TRIM(m.unidade_snapshot),''),'Não registrada') AS unidade "
         "FROM estoque_movimentos m "
         "LEFT JOIN funcionarios f ON f.id = m.funcionario_id "
         "LEFT JOIN estoque e ON e.id = m.estoque_id "
         "WHERE m.tipo='Saída' AND m.funcionario_id IS NOT NULL "
         "AND COALESCE(NULLIF(m.item_tipo,''),'EPI')='EPI'")
    p = []
    if funcionario_id:
        q += " AND m.funcionario_id=?"; p.append(funcionario_id)
    q += " ORDER BY m.id DESC"
    return rows_to_dict(conn.execute(q, p).fetchall())

def get_funcionarios_com_epi(conn):
    """Fichas ativas ou desligadas ainda dentro da retenção de cinco anos."""
    rows = conn.execute(
        "SELECT f.id AS funcionario_id, f.nome AS funcionario_nome, f.funcao AS funcao, "
        "f.status, f.excluido_em, f.reter_ate, "
        "COUNT(m.id) AS n_entregas, MAX(m.timestamp) AS ultima "
        "FROM funcionarios f "
        "JOIN estoque_movimentos m ON m.funcionario_id = f.id AND m.tipo='Saída' "
        "AND COALESCE(NULLIF(m.item_tipo,''),'EPI')='EPI' "
        "WHERE f.excluido_em IS NULL OR "
        "(f.reter_ate IS NOT NULL AND date(f.reter_ate)>=hoje_br()) "
        "GROUP BY f.id, f.nome, f.funcao, f.status, f.excluido_em, f.reter_ate "
        "ORDER BY f.nome"
    ).fetchall()
    return rows_to_dict(rows)

def get_dashboard_stats(conn):
    """Stats agregados em queries unicas. Substitui 5 fetchs separados no dashboard
    e reduz N+1 em pelo menos 80% pra dashboard que carrega a cada navegacao."""
    fer = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='Disponível' THEN 1 ELSE 0 END) AS disp, "
        "SUM(CASE WHEN status='Em Uso'     THEN 1 ELSE 0 END) AS uso, "
        "SUM(CASE WHEN status='Manutenção' THEN 1 ELSE 0 END) AS manut, "
        "SUM(CASE WHEN status='Para peças' THEN 1 ELSE 0 END) AS pecas "
        "FROM ferramentas"
    ).fetchone()
    est = conn.execute(
        "SELECT SUM(CASE WHEN CAST(estoque_min AS REAL) > 0 "
        "AND CAST(quantidade AS REAL) <= CAST(estoque_min AS REAL) THEN 1 ELSE 0 END) AS critico "
        "FROM estoque"
    ).fetchone()
    obr = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='Em Andamento' THEN 1 ELSE 0 END) AS andamento "
        "FROM obras"
    ).fetchone()
    mov = conn.execute(
        "SELECT SUM(CASE WHEN status='Ativa' THEN 1 ELSE 0 END) AS ativas FROM movimentacoes"
    ).fetchone()
    func = conn.execute(
        "SELECT COUNT(*) AS ativos FROM funcionarios WHERE status='Ativo'"
    ).fetchone()
    return {
        "total_ferramentas":       fer["total"] or 0,
        "ferramentas_disponiveis": fer["disp"]  or 0,
        "ferramentas_em_uso":      fer["uso"]   or 0,
        "ferramentas_manut":       fer["manut"] or 0,
        "ferramentas_para_pecas":  fer["pecas"] or 0,
        "estoque_critico":         est["critico"] or 0,
        "obras_ativas":            obr["andamento"] or 0,
        "obras_andamento":         obr["andamento"] or 0,
        "total_obras":             obr["total"] or 0,
        "movimentacoes_ativas":    mov["ativas"] or 0,
        "movs_ativas":             mov["ativas"] or 0,
        "funcionarios_ativos":     func["ativos"] or 0,
    }

def get_estoque_movimentos(conn, limit=200):
    return rows_to_dict(conn.execute(
        "SELECT * FROM estoque_movimentos ORDER BY timestamp DESC, id DESC LIMIT ?", (limit,)
    ).fetchall())

def get_estoque_movimentos_item(conn, estoque_id, limit=50):
    return rows_to_dict(conn.execute(
        "SELECT * FROM estoque_movimentos WHERE estoque_id=? ORDER BY timestamp DESC, id DESC LIMIT ?",
        (estoque_id, limit)
    ).fetchall())

# ── BUSCA GLOBAL (índice FTS5 unificado) ──────────────────────────
# A barra de busca (Ctrl+K) roda sobre UM índice full-text. Antes eram 4 queries
# LIKE '%q%' independentes: sem ranking, cegas a acento e com LIMIT por tipo.
#
# Desenho:
# • busca_idx (FTS5, tokenizer unicode61 remove_diacritics 2) → 'joao' acha
#   'João'. O LIKE do SQLite só dobra caixa em ASCII e nunca dobra acento.
# • Triggers por tabela mantêm o índice em dia. É DDL, então vale para QUALQUER
#   caminho de escrita — inclusive conn.execute() cru fora do database.py, que
#   uma sincronia em Python deixaria passar silenciosamente.
# • _BUSCA_FONTES é a fonte única: gera os triggers, o backfill, o fallback LIKE
#   e o mapa tipo→permissão que routes/api.py consome. Registrar entidade nova
#   OBRIGA declarar a perm — fail-closed, mesmo padrão do _NOTIF_BLOCOS.
#
# `label` é indexado (peso alto no bm25) e também exibido; `corpo` junta o resto
# do texto pesquisável. O FTS5 casa tokens na LINHA inteira, então buscar
# "Furadeira 1" acha a ferramenta cujo label é exatamente isso — o LIKE antigo
# comparava só a coluna `tipo` e devolvia nada para o texto que ele mesmo exibia.
#
# Nota: o nome da obra NÃO entra no corpo do diário de propósito. Entraria e
# qualquer busca por obra despejaria dezenas de diários empatados por cima da
# própria obra — o resultado certo. Acha-se a obra e navega-se para os diários.
_BUSCA_FONTES = {
    "ferramenta": {
        "tabela": "ferramentas",
        "perm":   "ferramentas",
        "icon":   "fa-wrench",
        "url":    "/ferramentas?ferramenta={id}",
        "label":  "COALESCE(NEW.tipo,'') || ' ' || COALESCE(NEW.numero_tipo,'')",
        "sub":    "COALESCE(NEW.status,'')",
        "corpo":  ("COALESCE(NEW.tipo,'') || ' ' || COALESCE(NEW.numero_tipo,'') || ' ' ||"
                   " COALESCE(NEW.local,'') || ' ' || COALESCE(NEW.responsavel_nome,'') || ' ' ||"
                   " COALESCE(NEW.marca,'') || ' ' || COALESCE(NEW.observacoes,'')"),
    },
    "estoque": {
        "tabela": "estoque",
        "perm":   "estoque",
        "icon":   "fa-warehouse",
        "url":    "/estoque/item/{id}",
        "label":  "COALESCE(NEW.produto,'')",
        "sub":    "COALESCE(NULLIF(NEW.categoria,''),'Estoque')",
        "corpo":  ("COALESCE(NEW.produto,'') || ' ' || COALESCE(NEW.categoria,'') || ' ' ||"
                   " COALESCE(NEW.unidade,'') || ' ' || COALESCE(NEW.fornecedor,'') || ' ' ||"
                   " COALESCE(NEW.observacoes,'') || ' ' || COALESCE(NEW.marca,'') || ' ' ||"
                   " COALESCE(NEW.modelo,'') || ' ' || COALESCE(NEW.codigo_interno,'') || ' ' ||"
                   " COALESCE(NEW.codigo_barras,'') || ' ' || COALESCE(NEW.localizacao,'') || ' ' ||"
                   " COALESCE(NEW.especificacoes,'')"),
    },
    "obra": {
        "tabela": "obras",
        "perm":   "obras",
        "icon":   "fa-hard-hat",
        "url":    "/obras?obra={id}",
        "label":  "COALESCE(NEW.nome,'')",
        "sub":    "COALESCE(NULLIF(NEW.cliente,''), NEW.status, '')",
        "corpo":  ("COALESCE(NEW.nome,'') || ' ' || COALESCE(NEW.cliente,'') || ' ' ||"
                   " COALESCE(NEW.endereco,'') || ' ' || COALESCE(NEW.equipe,'') || ' ' ||"
                   " COALESCE(NEW.status,'') || ' ' || COALESCE(NEW.observacoes,'')"),
    },
    "funcionario": {
        "tabela": "funcionarios",
        "perm":   "funcionarios",
        "icon":   "fa-user",
        "url":    "/funcionarios?funcionario={id}",
        "label":  "COALESCE(NEW.nome,'')",
        "sub":    "COALESCE(NULLIF(NEW.funcao,''), NEW.status, '')",
        "corpo":  ("COALESCE(NEW.nome,'') || ' ' || COALESCE(NEW.funcao,'') || ' ' ||"
                   " COALESCE(NEW.email,'') || ' ' || COALESCE(NEW.telefone,'') || ' ' ||"
                   " COALESCE(NEW.observacoes,'')"),
    },
    "diario": {
        "tabela": "diarios",
        "perm":   "diario",
        "icon":   "fa-book",
        "url":    "/diarios/{id}",
        "label":  "COALESCE(NEW.numero,'')",
        "sub":    "COALESCE(NEW.data,'') || ' · ' || COALESCE(NEW.status,'')",
        "corpo":  ("COALESCE(NEW.numero,'') || ' ' || COALESCE(NEW.equipe_nome,'') || ' ' ||"
                   " COALESCE(NEW.resumo,'') || ' ' || COALESCE(NEW.responsavel,'') || ' ' ||"
                   " COALESCE(NEW.dds_tema,'') || ' ' || COALESCE(NEW.equipamentos,'')"),
    },
}

# Mapa tipo→permissão exportado para routes/api.py (não duplicar lá).
BUSCA_PERM_POR_TIPO = {tipo: spec["perm"] for tipo, spec in _BUSCA_FONTES.items()}

# Ordem das colunas importa: os pesos do bm25() são posicionais.
_BUSCA_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS busca_idx USING fts5(
    tipo   UNINDEXED,
    ref_id UNINDEXED,
    label,
    sub    UNINDEXED,
    corpo,
    tokenize='unicode61 remove_diacritics 2'
);
"""
# Casar no label vale ~10x casar no corpo: quem procura "Furadeira" quer a
# ferramenta, não a obra que menciona furadeira nas observações.
_BUSCA_BM25 = "bm25(busca_idx, 0.0, 0.0, 10.0, 0.0, 1.0)"


def _busca_expr(spec, campo, prefixo="NEW."):
    """Expressão SQL do campo. prefixo='' converte a mesma expressão do trigger
    (NEW.x) para um SELECT direto na tabela (x) — backfill e fallback reusam a
    definição em vez de repeti-la e sair de sincronia."""
    return spec[campo].replace("NEW.", prefixo)


def _busca_triggers_sql(tipo, spec):
    tabela = spec["tabela"]
    insere = ("INSERT INTO busca_idx (tipo, ref_id, label, sub, corpo) VALUES ("
              f"'{tipo}', NEW.id, {spec['label']}, {spec['sub']}, {spec['corpo']})")
    remove = f"DELETE FROM busca_idx WHERE tipo='{tipo}' AND ref_id=OLD.id"
    return (
        f"CREATE TRIGGER IF NOT EXISTS trg_busca_{tabela}_ai "
        f"AFTER INSERT ON {tabela} BEGIN {insere}; END",
        f"CREATE TRIGGER IF NOT EXISTS trg_busca_{tabela}_au "
        f"AFTER UPDATE ON {tabela} BEGIN {remove}; {insere}; END",
        f"CREATE TRIGGER IF NOT EXISTS trg_busca_{tabela}_ad "
        f"AFTER DELETE ON {tabela} BEGIN {remove}; END",
    )


def _busca_backfill_tipo(conn, tipo, spec):
    conn.execute("DELETE FROM busca_idx WHERE tipo=?", (tipo,))
    conn.execute(
        "INSERT INTO busca_idx (tipo, ref_id, label, sub, corpo) "
        f"SELECT '{tipo}', id, {_busca_expr(spec, 'label', '')},"
        f" {_busca_expr(spec, 'sub', '')}, {_busca_expr(spec, 'corpo', '')}"
        f" FROM {spec['tabela']}" +
        (" WHERE excluido_em IS NULL" if tipo == "funcionario" else ""))


def busca_disponivel(conn):
    """FTS5 é opcional na compilação do SQLite. Sem ele, a busca cai no LIKE."""
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='busca_idx'"
    ).fetchone())


def reindexar_busca(conn):
    """Reconstrói o índice inteiro a partir das tabelas de origem.
    Uso: manutenção, ou depois de escrita em massa com os triggers ausentes."""
    if not busca_disponivel(conn):
        return 0
    for tipo, spec in _BUSCA_FONTES.items():
        _busca_backfill_tipo(conn, tipo, spec)
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM busca_idx").fetchone()[0]


def _ensure_busca_index(conn):
    """Cria busca_idx + triggers e faz o backfill inicial. Idempotente."""
    try:
        conn.executescript(_BUSCA_DDL)
    except sqlite3.OperationalError:
        # SQLite compilado sem FTS5 → segue sem índice; a busca usa o LIKE.
        return False
    for tipo, spec in _BUSCA_FONTES.items():
        atualizar_estoque = False
        if tipo == 'estoque':
            anterior = conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='trg_busca_estoque_ai'").fetchone()
            atualizar_estoque = bool(anterior and 'NEW.codigo_interno' not in anterior['sql'])
            if atualizar_estoque:
                for sufixo in ('ai', 'au', 'ad'):
                    conn.execute(f'DROP TRIGGER IF EXISTS trg_busca_estoque_{sufixo}')
        for sql in _busca_triggers_sql(tipo, spec):
            conn.execute(sql)
        if atualizar_estoque:
            _busca_backfill_tipo(conn, tipo, spec)
        # Backfill por tipo (não pelo total): assim uma entidade nova registrada
        # depois é indexada em banco que já tem as antigas.
        indexados = conn.execute(
            "SELECT COUNT(*) FROM busca_idx WHERE tipo=?", (tipo,)).fetchone()[0]
        if indexados == 0:
            origem = conn.execute(
                f"SELECT COUNT(*) FROM {spec['tabela']}").fetchone()[0]
            if origem:
                _busca_backfill_tipo(conn, tipo, spec)
    conn.commit()
    return True


def _fts_query(termo):
    """Traduz texto do usuário para a sintaxe do FTS5.

    Quebra em palavras e cita cada uma, então '%', '_', aspas e os operadores do
    FTS5 (AND/OR/NOT/NEAR/*) digitados viram texto literal — nunca sintaxe. Isso
    mata de vez o '%' que antes casava com tudo, e evita o syntax error que uma
    aspa solta provocaria.

    Token de TEXTO vira prefixo ('furad' acha 'Furadeira'). Token puramente
    NUMÉRICO fica EXATO — senão 'Furadeira 1' também casaria 'Furadeira 12' (o
    prefixo '1'* pega '12', '10'...). Número o usuário sabe inteiro; texto ele
    completa. (Se o termo é todo dígito, mantém prefixo p/ autocomplete numérico.)
    """
    tokens = [t for t in _re.split(r"\W+", termo or "", flags=_re.UNICODE) if t]
    so_digitos = all(t.isdigit() for t in tokens) if tokens else False
    partes = []
    for t in tokens:
        exato = t.isdigit() and not so_digitos    # número junto de texto → exato
        partes.append('"' + t + '"' + ('' if exato else '*'))
    return " ".join(partes)


def _like_escape(s):
    """Neutraliza os curingas do LIKE no texto do usuário (usado no fallback)."""
    return (s or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _busca_resultado(tipo, ref_id, label, sub):
    spec = _BUSCA_FONTES[tipo]
    return {"type": tipo, "icon": spec["icon"], "label": label,
            "sub": sub, "url": spec["url"].format(id=ref_id)}


def _search_fts(conn, termo, limit, tipos):
    """Busca no índice. Devolve None se o FTS5 não estiver disponível."""
    if not busca_disponivel(conn):
        return None
    match = _fts_query(termo)
    if not match:
        return None
    marcadores = ",".join("?" * len(tipos))
    try:
        rows = conn.execute(
            f"SELECT tipo, ref_id, label, sub FROM busca_idx"
            f" WHERE busca_idx MATCH ? AND tipo IN ({marcadores})"
            f" ORDER BY {_BUSCA_BM25} LIMIT ?",
            [match, *tipos, limit]).fetchall()
    except sqlite3.OperationalError:
        return None
    return [_busca_resultado(r["tipo"], r["ref_id"], r["label"], r["sub"])
            for r in rows]


def _search_like(conn, termo, limit, tipos):
    """Fallback por substring. Cobre o sufixo ('radeira' → 'Furadeira'), que o
    FTS5 não casa, e o caso de SQLite sem FTS5. unaccent() nos dois lados mantém
    a busca insensível a acento também aqui.

    Sem bm25 pra ordenar entre tipos, faz merge ROUND-ROBIN: puxa até `limit` de
    cada tipo e intercala. Antes concatenava por ordem do dict e cortava no fim,
    então tipos posteriores sumiam quando os primeiros já enchiam o limite —
    'radeira' com 20 ferramentas escondia estoque/obras apesar de casarem."""
    alvo = "%" + _like_escape(termo) + "%"
    por_tipo = []
    for tipo in tipos:
        spec = _BUSCA_FONTES[tipo]
        rows = conn.execute(
            f"SELECT id, {_busca_expr(spec, 'label', '')} AS label,"
            f" {_busca_expr(spec, 'sub', '')} AS sub"
            f" FROM {spec['tabela']}"
            f" WHERE unaccent({_busca_expr(spec, 'corpo', '')}) LIKE unaccent(?) ESCAPE '\\'"
            + (" AND excluido_em IS NULL" if tipo == "funcionario" else "") +
            " LIMIT ?", (alvo, limit)).fetchall()
        por_tipo.append([_busca_resultado(tipo, r["id"], r["label"], r["sub"])
                         for r in rows])
    out = []
    for i in range(limit):              # intercala 1 de cada tipo por rodada
        for lst in por_tipo:
            if i < len(lst):
                out.append(lst[i])
                if len(out) >= limit:
                    return out
    return out


def _count_fts(conn, termo, tipos):
    match = _fts_query(termo)
    if not match or not busca_disponivel(conn):
        return None
    marcadores = ",".join("?" * len(tipos))
    try:
        return conn.execute(
            f"SELECT COUNT(*) FROM busca_idx"
            f" WHERE busca_idx MATCH ? AND tipo IN ({marcadores})",
            [match, *tipos]).fetchone()[0]
    except sqlite3.OperationalError:
        return None


def _count_like(conn, termo, tipos):
    alvo = "%" + _like_escape(termo) + "%"
    total = 0
    for tipo in tipos:
        spec = _BUSCA_FONTES[tipo]
        total += conn.execute(
            f"SELECT COUNT(*) FROM {spec['tabela']}"
            f" WHERE unaccent({_busca_expr(spec, 'corpo', '')}) LIKE unaccent(?)"
            f" ESCAPE '\\'" +
            (" AND excluido_em IS NULL" if tipo == "funcionario" else ""),
            (alvo,)).fetchone()[0]
    return total


def _busca_tipos(tipos):
    if tipos is None:
        return list(_BUSCA_FONTES)
    # dict.fromkeys deduplica preservando ordem: tipos repetidos dobrariam
    # resultados e total no caminho LIKE (que itera `for tipo in tipos`).
    return [t for t in dict.fromkeys(tipos) if t in _BUSCA_FONTES]


def _busca(conn, q, limit, tipos):
    """Motor da busca: devolve (resultados, total).

    FTS5 x fallback é decidido UMA vez, aqui, e vale para os dois retornos. Se
    cada um decidisse por conta, uma busca por sufixo ('radeira') viria com item
    na lista e total=0 — o total é do FTS, que não casa sufixo, e a lista é do
    LIKE, que casa.
    """
    termo = (q or "").strip()
    tipos = _busca_tipos(tipos)
    if len(termo) < 2 or not tipos:
        return [], 0
    limit = max(1, min(int(limit or 20), 100))
    rows = _search_fts(conn, termo, limit, tipos)
    if rows:
        total = _count_fts(conn, termo, tipos)
        return rows, (len(rows) if total is None else total)
    # None (SQLite sem FTS5) ou vazio (só casaria por sufixo) → LIKE nos dois.
    return (_search_like(conn, termo, limit, tipos),
            _count_like(conn, termo, tipos))


# ── "Você quis dizer?" — correção de digitação LOCAL ───────────────
# Sem LLM/API: erro de digitação é problema clássico de distância de edição.
# Compara o que a pessoa digitou com o vocabulário que já está no índice e
# sugere o termo mais próximo. difflib é da biblioteca padrão — zero dependência,
# zero chamada externa, offline, privado (nada de dado sai da máquina).
def _busca_vocabulario(conn, tipos=None):
    """Conjunto de tokens (sem acento) do texto indexado. Fonte: label+corpo do
    busca_idx — o MESMO texto que a busca cobre, então só sugere o que existe.
    `tipos` restringe ao escopo de permissão (não vaza termo de domínio proibido).

    Sem cache: é reconstruído a cada busca-sem-resultado (caminho raro) porque
    qualquer assinatura barata do índice (count, max_rowid) NÃO detecta edição do
    registro de maior rowid — o trigger faz DELETE+INSERT e o SQLite reusa o mesmo
    rowid, servindo vocabulário obsoleto. Como o índice é pequeno, reconstruir é
    barato e sempre correto."""
    tipos = _busca_tipos(tipos)
    vocab = set()
    def _colher(texto):
        for tok in _re.split(r"\W+", _unaccent(texto or ""), flags=_re.UNICODE):
            if len(tok) >= 3:           # ignora tokens minúsculos (ruído)
                vocab.add(tok)
    if busca_disponivel(conn) and tipos:
        marcadores = ",".join("?" * len(tipos))
        for row in conn.execute(
            f"SELECT label, corpo FROM busca_idx WHERE tipo IN ({marcadores})", tipos):
            _colher(row["label"]); _colher(row["corpo"])
    else:
        # Sem FTS5: monta o vocabulário direto das tabelas de origem.
        for tipo in tipos:
            spec = _BUSCA_FONTES[tipo]
            expr = _busca_expr(spec, "corpo", "")
            for row in conn.execute(f"SELECT {expr} AS c FROM {spec['tabela']}"):
                _colher(row["c"])
    return vocab


def _sugerir_correcao(conn, termo, tipos=None):
    """Termo corrigido (string) ou None. Corrige token a token — 'tinta acrilca'
    conserta só 'acrilca'. cutoff alto pra não sugerir bobagem."""
    tokens = [t for t in _re.split(r"\W+", _unaccent(termo or ""), flags=_re.UNICODE)
              if len(t) >= 2]
    if not tokens:
        return None
    vocab = _busca_vocabulario(conn, tipos)
    if not vocab:
        return None
    vocab_list = list(vocab)
    corrigidos, mudou = [], False
    for tok in tokens:
        if tok in vocab:                # já existe: não mexe
            corrigidos.append(tok)
            continue
        # Trava de comprimento: não corrige palavra longa numa curta demais
        # (ex.: 'parafso' NÃO vira 'para', palavra comum de "VELCRO PARA ...").
        # Permite candidato até 2 chars menor — cobre letra dobrada/faltando.
        perto = _difflib.get_close_matches(tok, vocab_list, n=3, cutoff=0.72)
        escolha = next((p for p in perto if len(p) >= len(tok) - 2), None)
        if escolha:
            corrigidos.append(escolha); mudou = True
        else:
            corrigidos.append(tok)
    return " ".join(corrigidos) if mudou else None


def search_paged(conn, q, limit=20, tipos=None):
    """Busca global — ponto de entrada único. Devolve {results, total, correcao}.

    Ordenada por relevância (bm25). `tipos` restringe as entidades: routes/api.py
    passa só as que o usuário pode ver, então o LIMIT é aplicado DEPOIS do corte
    de permissão — antes o filtro rodava em Python sobre um LIMIT já gasto com
    registros invisíveis, e quem não tinha uma permissão recebia menos
    resultados dos que tinha direito.

    `total` ignora o LIMIT e alimenta o "mostrando N de M" da barra — antes o
    corte era silencioso e ninguém sabia que havia mais.

    `correcao`: quando a busca não acha NADA, tenta corrigir a digitação (local,
    via difflib) e refaz. Se o termo corrigido acha algo, devolve os resultados
    dele + {de, para} pra tela mostrar "mostrando «para»". Senão, None.
    """
    rows, total = _busca(conn, q, limit, tipos)
    correcao = None
    if total == 0:
        sugestao = _sugerir_correcao(conn, q, tipos)
        original = _unaccent((q or "").strip())
        if sugestao and sugestao != original:
            alt_rows, alt_total = _busca(conn, sugestao, limit, tipos)
            if alt_total > 0:           # só corrige se o termo corrigido acha algo
                rows, total = alt_rows, alt_total
                correcao = {"de": (q or "").strip(), "para": sugestao}
    return {"results": rows, "total": total, "correcao": correcao}

# ── DELETE FERRAMENTA ─────────────────────────────────────────────
# Ferramentas sem operações abertas podem ir para a lixeira.
# Componentes são arquivados; movimentações encerradas e manutenções permanecem
# no histórico. A restauração reutiliza o ID original e recusa conflitos.

def count_ferramenta_refs(conn, id_):
    """Conta referencias da ferramenta em tabelas filhas.
    Uso: previa UI (quantos itens serao apagados) + audit pre-delete."""
    return {
        'componentes':   conn.execute("SELECT COUNT(*) FROM componentes WHERE ferramenta_id=?",   (id_,)).fetchone()[0],
        'manutencoes':   conn.execute("SELECT COUNT(*) FROM manutencoes WHERE ferramenta_id=?",   (id_,)).fetchone()[0],
        'movimentacoes': conn.execute("SELECT COUNT(*) FROM movimentacoes WHERE ferramenta_id=?", (id_,)).fetchone()[0],
    }

# ── LIXEIRA (soft-delete por arquivamento) ────────────────────────
def arquivar(conn, tipo, ref_id, rotulo, snapshot, quem=""):
    """Grava um snapshot JSON do que será excluído (recuperável)."""
    conn.execute(
        "INSERT INTO lixeira (tipo, ref_id, rotulo, snapshot_json, excluido_por, excluido_em)"
        " VALUES (?,?,?,?,?,?)",
        (tipo, ref_id, rotulo, _json.dumps(snapshot, ensure_ascii=False, default=str),
         quem, _now())
    )

def _safe_ident(name):
    """Valida identificador SQL (nome de tabela/coluna) interpolado em f-string —
    SQLite não parametriza identificadores. Bloqueia injeção via nome malicioso.
    Todos os callers usam literais fixos; isto é defesa-em-profundidade."""
    if not isinstance(name, str) or not name.isidentifier():
        raise ValueError(f"Identificador SQL inválido: {name!r}")
    return name

def _snapshot(conn, table, where, params, children=None):
    """Captura linha-mãe (1ª) + filhos opcionais como dict. children: lista de
    (tabela_filha, coluna_fk)."""
    row = conn.execute(f"SELECT * FROM {_safe_ident(table)} WHERE {where}", params).fetchone()
    if not row:
        return None
    snap = {"_tabela": table, "pai": dict(row), "filhos": {}}
    for ftab, fk in (children or []):
        snap["filhos"][ftab] = rows_to_dict(
            conn.execute(f"SELECT * FROM {_safe_ident(ftab)} WHERE {_safe_ident(fk)}=?",
                         (row["id"],)).fetchall())
    return snap

def _reinsert(conn, table, row):
    """Re-insere uma linha (ignora 'id' → novo autoincrement). Retorna novo id."""
    cols = [c for c in row.keys() if c != "id"]
    ph = ",".join("?" for _ in cols)
    cur = conn.execute(
        f"INSERT INTO {_safe_ident(table)} ({','.join(_safe_ident(c) for c in cols)}) VALUES ({ph})",
        [row[c] for c in cols])
    return cur.lastrowid

def get_lixeira(conn, tipo=None, limit=200):
    q = "SELECT * FROM lixeira"
    p = []
    if tipo:
        q += " WHERE tipo=?"; p.append(tipo)
    q += " ORDER BY id DESC LIMIT ?"; p.append(limit)
    return rows_to_dict(conn.execute(q, p).fetchall())

def restaurar_lixeira(conn, lix_id, quem=''):
    from services.transacoes import transacao
    with transacao(conn):
        return _restaurar_lixeira(conn, lix_id, quem=quem)


def _restaurar_lixeira(conn, lix_id, quem=''):
    """Restaura cadastro e filhos; ferramentas conservam a identidade original.
    Históricos existentes não são duplicados. Retorna (tipo, id) ou None."""
    r = conn.execute("SELECT * FROM lixeira WHERE id=?", (lix_id,)).fetchone()
    if not r:
        return None
    snap = _safe_json_loads(r["snapshot_json"], {})
    if not snap or "pai" not in snap:
        return None
    fk_por_tabela = {"componentes": "ferramenta_id", "kit_itens": "kit_id",
                     "pedido_itens": "pedido_id"}
    if r['tipo'] == 'ferramenta':
        pai = snap['pai']
        if snap.get('_tabela') != 'ferramentas' or pai.get('status') not in ('Disponível', 'Para peças'):
            raise ValidationError('Este arquivo contém uma ferramenta com situação pendente. Regularize o registro antes de restaurar.')
        if any(m.get('status') == 'Ativa' for m in snap.get('filhos', {}).get('movimentacoes', [])):
            raise ValidationError('Este arquivo contém retirada aberta e exige conferência antes da restauração.')
        from services.regularizacao_movimentacoes import arquivo_regularizado
        if any(m.get('status') not in ('Concluída', 'Corrigida')
               and not arquivo_regularizado(conn, m, pai.get('id'))
               for m in snap.get('filhos', {}).get('movimentacoes', [])):
            raise ValidationError('O histórico arquivado contém uma situação que exige conferência.')
        if any(m.get('status') == 'Em Manutenção' for m in snap.get('filhos', {}).get('manutencoes', [])):
            raise ValidationError('Este arquivo contém manutenção aberta e exige conferência antes da restauração.')
        from services.categorias_ferramentas import tipo_para_restauracao
        pai = {**pai, 'tipo': tipo_para_restauracao(conn, pai.get('tipo'))}
        novo_id = pai.get('id')
        if conn.execute("SELECT 1 FROM movimentacoes WHERE ferramenta_id=? "
                        "AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')) LIMIT 1",
                        (novo_id,)).fetchone():
            raise ValidationError('Há movimentação pendente ou incerta para esta ferramenta. Confira o histórico antes de restaurar.')
        if conn.execute('SELECT 1 FROM ferramentas WHERE id=? OR (tipo=? AND numero_tipo=?)',
                        (novo_id, pai.get('tipo'), pai.get('numero_tipo'))).fetchone():
            raise ValidationError('Já existe uma ferramenta com esta identificação. O número pode ter sido reutilizado; o arquivo e seu histórico foram preservados na lixeira. Confira os cadastros antes de restaurar.')
        for movimento in snap.get('filhos', {}).get('movimentacoes', []):
            existente = conn.execute('SELECT ferramenta_id FROM movimentacoes WHERE id=?', (movimento.get('id'),)).fetchone()
            if existente and existente['ferramenta_id'] != novo_id:
                raise ValidationError('Conflito no histórico arquivado. A restauração exige conferência.')
            if not existente:
                if movimento.get('status') not in ('Concluída', 'Corrigida'):
                    raise ValidationError('O histórico arquivado contém uma situação que exige conferência.')
                registro = {**movimento, 'ferramenta_id': novo_id}
                colunas = list(registro)
                conn.execute(f"INSERT INTO movimentacoes ({','.join(_safe_ident(c) for c in colunas)}) VALUES ({','.join('?' for _ in colunas)})", [registro[c] for c in colunas])
        pai = {**pai, 'versao': int(pai.get('versao', 0)) + 1}
        cols = list(pai)
        conn.execute(f"INSERT INTO ferramentas ({','.join(_safe_ident(c) for c in cols)}) VALUES ({','.join('?' for _ in cols)})", [pai[c] for c in cols])
        conn.execute('UPDATE manutencoes SET ferramenta_id=? WHERE ferramenta_ref_id=? AND ferramenta_id IS NULL', (novo_id, novo_id))
    elif r['tipo'] == 'obra':
        from services.obras import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap, quem)
    elif r['tipo'] == 'cliente':
        from services.clientes import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap)
    elif r['tipo'] == 'equipe':
        from services.equipes import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap)
    elif r['tipo'] == 'diario':
        from services.diarios import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap)
    elif r['tipo'] == 'setor':
        from services.setores import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap, quem)
    elif r['tipo'] == 'funcionario':
        from services.funcionarios import restaurar_arquivo
        novo_id = restaurar_arquivo(conn, snap, quem)
    else:
        novo_id = _reinsert(conn, snap["_tabela"], snap["pai"])
    for ftab, filhos in (snap.get("filhos") or {}).items():
        fk = fk_por_tabela.get(ftab)
        if not fk:
            continue  # histórico (movimentações/manutenções) é arquivo-só: não re-insere
        for filho in filhos:
            d = dict(filho); d[fk] = novo_id
            _reinsert(conn, ftab, d)
    conn.execute("DELETE FROM lixeira WHERE id=?", (lix_id,))
    return (r["tipo"], novo_id)

def descartar_lixeira(conn, lix_id):
    """Remove definitivamente um item da lixeira (sem restaurar)."""
    conn.execute("DELETE FROM lixeira WHERE id=?", (lix_id,))
    conn.commit()

def _cascade_ferramenta_refs(conn, id_):
    """Remove filhos operacionais; manutenção concluída é histórico preservado.

    Tabelas sem FK declarada (movimentacoes) são tratadas explicitamente.
    ``manutencoes.ferramenta_id`` vira NULL via ON DELETE SET NULL.
    """
    conn.execute("DELETE FROM componentes   WHERE ferramenta_id=?", (id_,))
    # Movimentações encerradas continuam consultáveis pelo identificador histórico.

def delete_ferramenta(conn, id_, quem=""):
    """Arquiva uma ferramenta sem operações abertas, preservando os eventos."""
    from services.transacoes import transacao
    with transacao(conn):
        snapshot = conn.execute("SELECT * FROM ferramentas WHERE id=?", (id_,)).fetchone()
        if not snapshot:
            raise ValueError(f"Ferramenta id={id_} nao existe.")
        if conn.execute(
            "SELECT 1 FROM manutencoes WHERE ferramenta_id=? "
            "AND status='Em Manutenção' LIMIT 1", (id_,)
        ).fetchone():
            raise ValidationError(
                "Conclua a manutenção aberta antes de excluir esta ferramenta."
            )
        if snapshot['status'] == 'Em Uso' or conn.execute(
            "SELECT 1 FROM movimentacoes WHERE ferramenta_id=? AND status='Ativa'", (id_,)
        ).fetchone():
            raise ValidationError('Registre a devolução antes de excluir esta ferramenta.')
        if snapshot['status'] == 'Manutenção':
            raise ValidationError('Regularize a manutenção antes de excluir esta ferramenta.')
        if conn.execute("SELECT 1 FROM movimentacoes WHERE ferramenta_id=? "
                        "AND (status IS NULL OR status NOT IN ('Concluída','Corrigida')) LIMIT 1",
                        (id_,)).fetchone():
            raise ValidationError('Há movimentação com situação incerta. Regularize o histórico antes de excluir esta ferramenta.')
        rotulo = f"{snapshot['tipo']} {snapshot['numero_tipo']}"
        # Arquiva ferramenta + componentes + histórico completo (movimentações/manutenções)
        # na lixeira p/ preservar auditoria (quem levou/quando). Histórico é arquivo-só:
        # restaurar_lixeira re-insere só componentes (movs/manut não voltam às tabelas vivas).
        snap = _snapshot(conn, "ferramentas", "id=?", (id_,),
                         children=[("componentes", "ferramenta_id"),
                                   ("manutencoes", "ferramenta_id"),
                                   ("movimentacoes", "ferramenta_id")])
        if snap:
            arquivar(conn, "ferramenta", id_, rotulo, snap, quem)
        ref_counts = count_ferramenta_refs(conn, id_)
        _cascade_ferramenta_refs(conn, id_)
        conn.execute("DELETE FROM ferramentas WHERE id=?", (id_,))
        return {
            'label':    rotulo,
            'tipo':     snapshot['tipo'],
            'removed':  {
                'componentes': ref_counts['componentes'],
                'manutencoes': 0,
                'movimentacoes': 0,
            },
            'preserved': {'manutencoes': ref_counts['manutencoes'], 'movimentacoes': ref_counts['movimentacoes']},
        }

# ── DELETE ESTOQUE / KIT / OBRA ───────────────────────────────────
def delete_estoque(conn, id_, quem=""):
    # Bloqueia excluir item que está em kit no campo (saída pendente de devolução):
    # senão a devolução trava (reentrada não acha o item) e fica presa para sempre.
    aberto = conn.execute(
        "SELECT 1 FROM kit_retiradas r, json_each(r.itens_json) j "
        "WHERE r.status IN ('Em Campo','Aguardando Aprovação') "
        "AND CAST(json_extract(j.value,'$.item_id') AS INTEGER)=? LIMIT 1", (id_,)
    ).fetchone()
    if aberto:
        raise ValidationError("Este item está em um kit no campo (retirada pendente). "
                              "Conclua a devolução do kit antes de excluir o item.")
    snap = _snapshot(conn, "estoque", "id=?", (id_,))
    if snap:
        arquivar(conn, "estoque", id_, snap["pai"].get("produto", ""), snap, quem)
    # PRESERVA estoque_movimentos: são registro histórico (ficha de EPI NR-6 +
    # custo de obra). Antes apagava tudo silenciosamente, destruindo registro legal.
    conn.execute("DELETE FROM estoque WHERE id=?", (id_,))
    conn.commit()

def delete_kit(conn, id_, quem=""):
    snap = _snapshot(conn, "kits", "id=?", (id_,), children=[("kit_itens", "kit_id")])
    if snap:
        arquivar(conn, "kit", id_, snap["pai"].get("nome", ""), snap, quem)
    conn.execute("DELETE FROM kit_itens WHERE kit_id=?", (id_,))
    conn.execute("DELETE FROM kits WHERE id=?", (id_,))
    conn.commit()

def delete_obra(conn, id_, quem=""):
    from services.obras import excluir
    return excluir(conn, id_, quem)

# ── LISTAS SIMPLES (id + nome UNIQUE) ─────────────────────────────
# Helpers genéricos para tabelas de catálogo (categorias, marcas, ...).
# Cada wrapper específico fixa o nome da tabela — princípio DRY.
def _list_get(conn, table):
    return [r[0] for r in conn.execute(f"SELECT nome FROM {_safe_ident(table)} ORDER BY nome").fetchall()]

def _list_insert(conn, table, nome):
    nome = (nome or "").strip()
    if not nome: return False
    try:
        conn.execute(f"INSERT INTO {_safe_ident(table)} (nome) VALUES (?)", (nome,))
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False

def _list_delete(conn, table, nome):
    conn.execute(f"DELETE FROM {_safe_ident(table)} WHERE nome=?", (nome,))
    conn.commit()

# ── CATEGORIAS DE FERRAMENTA ──────────────────────────────────────
def get_categorias_ferramenta(conn):       return _list_get(conn, "categorias_ferramenta")
def insert_categoria_ferramenta(conn, nome): return _list_insert(conn, "categorias_ferramenta", nome)
def delete_categoria_ferramenta(conn, nome): return _list_delete(conn, "categorias_ferramenta", nome)

# ── MARCAS DE FERRAMENTA ──────────────────────────────────────────
def get_marcas_ferramenta(conn):       return _list_get(conn, "marcas_ferramenta")
def insert_marca_ferramenta(conn, nome): return _list_insert(conn, "marcas_ferramenta", nome)
def delete_marca_ferramenta(conn, nome): return _list_delete(conn, "marcas_ferramenta", nome)

# ── USUÁRIOS PENDENTES (auto-cadastro) ────────────────────────────
def get_usuarios_pendentes(conn):
    return rows_to_dict(conn.execute(
        "SELECT * FROM usuarios_pendentes ORDER BY created_at DESC"
    ).fetchall())

def insert_usuario_pendente(conn, nome, username, senha):
    from services.usuarios import solicitar_acesso
    return solicitar_acesso(conn, nome, username, senha)


def aprovar_usuario_pendente(conn, pendente_id, quem=""):
    from services.usuarios import aprovar_pendente
    return aprovar_pendente(conn, pendente_id, quem)


def rejeitar_usuario_pendente(conn, pendente_id):
    conn.execute("DELETE FROM usuarios_pendentes WHERE id=?", (pendente_id,))
    conn.commit()

# ── PEDIDOS ───────────────────────────────────────────────────────

def get_pedidos(conn, status=None):
    base = """
        SELECT p.*,
               COUNT(pi.id)                                             AS total_itens,
               SUM(CASE WHEN pi.status_item='Atendido' THEN 1 ELSE 0 END) AS itens_atendidos,
               SUM(CASE WHEN pi.status_item='Parcial'  THEN 1 ELSE 0 END) AS itens_parciais,
               SUM(CASE WHEN pi.status_item='Falta'    THEN 1 ELSE 0 END) AS itens_falta
        FROM pedidos p
        LEFT JOIN pedido_itens pi ON pi.pedido_id = p.id
    """
    if status and status != 'Todos':
        rows = conn.execute(base + " WHERE p.status=? GROUP BY p.id ORDER BY p.id DESC", (status,)).fetchall()
    else:
        rows = conn.execute(base + " GROUP BY p.id ORDER BY p.id DESC").fetchall()
    return rows_to_dict(rows)

def get_pedido(conn, id_):
    p = conn.execute("SELECT * FROM pedidos WHERE id=?", (id_,)).fetchone()
    if not p:
        return None
    pedido = dict(p)
    pedido['itens'] = rows_to_dict(conn.execute(
        "SELECT * FROM pedido_itens WHERE pedido_id=? ORDER BY id", (id_,)
    ).fetchall())
    pedido['movimentos'] = rows_to_dict(conn.execute(
        "SELECT * FROM estoque_movimentos WHERE pedido_id=? ORDER BY id", (id_,)
    ).fetchall())
    return pedido

def criar_pedido(conn, solicitante, funcionario_id, obra, observacoes, itens, criado_por, obra_id=None, chave=None):
    from services.pedidos import criar
    return criar(conn, solicitante, funcionario_id, obra, observacoes, itens, criado_por,
                 obra_id=obra_id, chave=chave)


def pedido_iniciar_separacao(conn, id_):
    """Pendente -> 'Em Separação' de forma atômica (UPDATE condicional, anti-TOCTOU/
    duplo-clique). Retorna True se transicionou; False se já não estava Pendente."""
    cur = conn.execute(
        "UPDATE pedidos SET status='Em Separação' WHERE id=? AND status='Pendente'", (id_,))
    conn.commit()
    return cur.rowcount == 1

_PEDIDO_ITEM_STATUS_VALIDOS = {"Atendido", "Parcial", "Falta"}

def confirmar_itens_pedido(conn, pedido_id, confirmacoes, usuario="Sistema", chave=None,
                           obra_id=None, funcionario_id=None):
    from services.pedidos import concluir
    return concluir(conn, pedido_id, confirmacoes, usuario=usuario, chave=chave,
                    obra_id=obra_id, funcionario_id=funcionario_id)


def cancelar_pedido(conn, id_):
    from services.pedidos import cancelar
    return cancelar(conn, id_)


def delete_pedido(conn, id_, quem=""):
    from services.transacoes import transacao
    with transacao(conn):
        if conn.execute('SELECT 1 FROM estoque_movimentos WHERE pedido_id=? LIMIT 1', (id_,)).fetchone():
            raise ValidationError('Este pedido possui baixas de estoque e deve permanecer no histórico.')
        snap = _snapshot(conn, "pedidos", "id=?", (id_,),
                         children=[("pedido_itens", "pedido_id")])
        if snap:
            rot = f"#{id_}: {snap['pai'].get('solicitante', '')}"
            arquivar(conn, "pedido", id_, rot, snap, quem)
        conn.execute("DELETE FROM pedido_itens WHERE pedido_id=?", (id_,))
        conn.execute("DELETE FROM pedidos WHERE id=?", (id_,))

# ═══════════════════════════════════════════════════════════════════
# DIÁRIO DE OBRAS — clientes, equipes, setores, diários (2026-07-01)
# ═══════════════════════════════════════════════════════════════════

# ── CLIENTES ──────────────────────────────────────────────────────
def get_clientes(conn, somente_ativos=False):
    q = "SELECT * FROM clientes"
    if somente_ativos:
        q += " WHERE ativo=1"
    return rows_to_dict(conn.execute(q + " ORDER BY nome").fetchall())

def get_cliente(conn, id_):
    r = conn.execute("SELECT * FROM clientes WHERE id=?", (id_,)).fetchone()
    return dict(r) if r else None

def insert_cliente(conn, d, *, chave=None):
    from services.clientes import criar
    return criar(conn, d, chave=chave)


def update_cliente(conn, id_, d, *, versao=None):
    from services.clientes import editar
    return editar(conn, id_, d, versao=versao)


def delete_cliente(conn, id_, quem=""):
    from services.clientes import excluir
    return excluir(conn, id_, quem)

# ── EQUIPES ───────────────────────────────────────────────────────
def get_equipes(conn, somente_ativas=False):
    q = ("SELECT e.*, f.nome AS encarregado_nome,"
         " (SELECT COUNT(*) FROM equipe_membros m WHERE m.equipe_id=e.id AND m.ativo=1) AS n_membros"
         " FROM equipes e LEFT JOIN funcionarios f ON f.id=e.encarregado_id")
    if somente_ativas:
        q += " WHERE e.ativo=1"
    return rows_to_dict(conn.execute(q + " ORDER BY e.nome").fetchall())

def get_equipe(conn, id_):
    r = conn.execute(
        "SELECT e.*, f.nome AS encarregado_nome FROM equipes e"
        " LEFT JOIN funcionarios f ON f.id=e.encarregado_id WHERE e.id=?", (id_,)).fetchone()
    if not r:
        return None
    eq = dict(r)
    eq["membros"] = rows_to_dict(conn.execute(
        "SELECT m.*, f.nome, f.funcao FROM equipe_membros m"
        " LEFT JOIN funcionarios f ON f.id=m.funcionario_id"
        " WHERE m.equipe_id=? AND m.ativo=1 ORDER BY f.nome", (id_,)).fetchall())
    return eq

def insert_equipe(conn, d, membros_ids=None, *, chave=None):
    from services.equipes import criar
    return criar(conn, d, membros_ids, chave=chave)


def update_equipe(conn, id_, d, membros_ids=None, *, versao=None):
    from services.equipes import editar
    return editar(conn, id_, d, membros_ids, versao=versao)


def delete_equipe(conn, id_, quem=""):
    from services.equipes import excluir
    return excluir(conn, id_, quem)

# ── SETORES DA OBRA ───────────────────────────────────────────────
def get_setores_obra(conn, obra_id):
    return rows_to_dict(conn.execute(
        "SELECT * FROM obra_setores WHERE obra_id=? ORDER BY nome", (obra_id,)).fetchall())

def insert_setor(conn, obra_id, d, *, chave=None, quem=''):
    from services.setores import criar
    return criar(conn, obra_id, d, chave=chave, quem=quem)


def delete_setor(conn, id_, quem='', *, versao=None, chave=None):
    from services.setores import excluir
    return excluir(conn, id_, quem, versao=versao, chave=chave)

# ── DIÁRIOS ───────────────────────────────────────────────────────
def _next_diario_num(conn):
    from services.diarios import reservar_numero
    return reservar_numero(conn)

_DIARIO_CAMPOS = (
    "obra_id", "setor_id", "equipe_id", "equipe_nome", "data", "hora_inicio",
    "hora_fim", "clima", "status_area", "resumo", "equipamentos", "dds",
    "dds_tema", "epis", "area_isolada", "trabalho_altura", "plataforma",
    "andaime", "escada", "houve_incidente", "obs_seguranca", "sem_pendencias",
)

def _diario_row_vals(d):
    from services.diarios import normalizar_cabecalho
    return normalizar_cabecalho(d)


def create_diario(conn, d, responsavel, *, commit=True):
    from services.diarios import criar
    return criar(conn, d, responsavel, commit=commit)


def update_diario(conn, id_, d, *, commit=True):
    from services.transacoes import transacao
    with transacao(conn, commit=commit):
        return _update_diario(conn, id_, d)


def _update_diario(conn, id_, d):
    """Atualiza cabeçalho. Só Rascunho/Correção são editáveis."""
    atual = conn.execute("SELECT * FROM diarios WHERE id=?", (id_,)).fetchone()
    if not atual:
        raise ValidationError("Diário não encontrado.")
    if atual["status"] not in ("Rascunho", "Correção"):
        raise ValidationError("Diário enviado/aprovado não pode ser editado.")
    # Mesmo guard do create: sem obra_id, _diario_row_vals daria KeyError (500).
    if not d.get("obra_id"):
        raise ValidationError("Selecione a obra.")
    vals = _diario_row_vals(d)
    from services.diarios import conferir_vinculos
    conferir_vinculos(conn, vals, atual)
    sets = ",".join(f"{c}=?" for c in _DIARIO_CAMPOS)
    conn.execute(f"UPDATE diarios SET {sets}, atualizado_em=? WHERE id=?",
                 (*[vals[c] for c in _DIARIO_CAMPOS], _now(), id_))

def replace_diario_filhos(conn, diario_id, servicos, efetivo, materiais, pendencias, *, commit=True):
    from services.transacoes import transacao
    with transacao(conn, commit=commit):
        return _replace_diario_filhos(conn, diario_id, servicos, efetivo, materiais, pendencias)


def _replace_diario_filhos(conn, diario_id, servicos, efetivo, materiais, pendencias):
    """Substitui as listas-filhas do diário (edição = regrava tudo, atômico).
    Mesma regra do update: só Rascunho/Correção."""
    atual = conn.execute("SELECT status FROM diarios WHERE id=?", (diario_id,)).fetchone()
    if not atual:
        raise ValidationError("Diário não encontrado.")
    if atual["status"] not in ("Rascunho", "Correção"):
        raise ValidationError("Diário enviado/aprovado não pode ser editado.")
    from services.diarios import normalizar_itens, conferir_efetivo
    servicos, efetivo, materiais, pendencias = normalizar_itens(servicos, efetivo, materiais, pendencias)
    conferir_efetivo(conn, diario_id, efetivo)
    conn.execute("DELETE FROM diario_servicos WHERE diario_id=?", (diario_id,))
    conn.execute("DELETE FROM diario_efetivo WHERE diario_id=?", (diario_id,))
    conn.execute("DELETE FROM diario_materiais WHERE diario_id=?", (diario_id,))
    conn.execute("DELETE FROM diario_pendencias WHERE diario_id=?", (diario_id,))
    for s in servicos:
        if not (s.get("descricao") or "").strip():
            continue
        from services.diarios import percentual_servico
        pct = percentual_servico(s.get('percentual'))
        conn.execute(
            "INSERT INTO diario_servicos (diario_id, descricao, local_especifico,"
            " percentual, observacoes) VALUES (?,?,?,?,?)",
            (diario_id, s["descricao"].strip(), s.get("local", ""),
             pct, s.get("obs", "")))
    for e in efetivo:
        if not (e.get("nome") or "").strip():
            continue
        conn.execute(
            "INSERT INTO diario_efetivo (diario_id, funcionario_id, nome, funcao_dia,"
            " hora_inicio, hora_fim, observacoes) VALUES (?,?,?,?,?,?,?)",
            (diario_id, e.get("funcionario_id") or None, e["nome"].strip(),
             e.get("funcao", ""), e.get("hora_inicio", ""), e.get("hora_fim", ""),
             e.get("obs", "")))
    for m in materiais:
        if not (m.get("material") or "").strip():
            continue
        conn.execute(
            "INSERT INTO diario_materiais (diario_id, material, quantidade, unidade,"
            " cor, observacoes) VALUES (?,?,?,?,?,?)",
            (diario_id, m["material"].strip(), m.get("quantidade", ""),
             m.get("unidade", ""), m.get("cor", ""), m.get("obs", "")))
    for p in pendencias:
        if not (p.get("descricao") or "").strip():
            continue
        conn.execute(
            "INSERT INTO diario_pendencias (diario_id, tipo, descricao,"
            " responsavel_solucao, prazo, status) VALUES (?,?,?,?,?,?)",
            (diario_id, p.get("tipo", "Outro"), p["descricao"].strip(),
             p.get("responsavel", ""), p.get("prazo", ""), p.get("status", "Aberta")))
    conn.execute("UPDATE diarios SET atualizado_em=? WHERE id=?", (_now(), diario_id))

def get_diario(conn, id_):
    r = conn.execute(
        "SELECT d.*, o.nome AS obra_nome, o.cliente AS obra_cliente_txt,"
        " c.nome AS cliente_nome, s.nome AS setor_nome"
        " FROM diarios d"
        " JOIN obras o ON o.id=d.obra_id"
        " LEFT JOIN clientes c ON c.id=o.cliente_id"
        " LEFT JOIN obra_setores s ON s.id=d.setor_id"
        " WHERE d.id=?", (id_,)).fetchone()
    if not r:
        return None
    dd = dict(r)
    dd["servicos"] = rows_to_dict(conn.execute(
        "SELECT * FROM diario_servicos WHERE diario_id=? ORDER BY id", (id_,)).fetchall())
    dd["efetivo"] = rows_to_dict(conn.execute(
        "SELECT * FROM diario_efetivo WHERE diario_id=? ORDER BY nome", (id_,)).fetchall())
    dd["materiais"] = rows_to_dict(conn.execute(
        "SELECT * FROM diario_materiais WHERE diario_id=? ORDER BY id", (id_,)).fetchall())
    dd["pendencias"] = rows_to_dict(conn.execute(
        "SELECT * FROM diario_pendencias WHERE diario_id=? ORDER BY id", (id_,)).fetchall())
    dd["fotos"] = rows_to_dict(conn.execute(
        "SELECT * FROM diario_fotos WHERE diario_id=? ORDER BY ordem, id", (id_,)).fetchall())
    return dd

def get_diarios(conn, obra_id=None, cliente_id=None, equipe_id=None,
                status=None, data_ini=None, data_fim=None, pend_abertas=False,
                limit=1000):
    q = ("SELECT d.id, d.numero, d.data, d.status, d.equipe_nome, d.responsavel,"
         " o.nome AS obra_nome, COALESCE(c.nome, o.cliente, '') AS cliente_nome,"
         " s.nome AS setor_nome,"
         " (SELECT COUNT(*) FROM diario_pendencias p WHERE p.diario_id=d.id"
         "   AND p.status IN ('Aberta','Em andamento')) AS pendencias_abertas,"
         " (SELECT COUNT(*) FROM diario_fotos f WHERE f.diario_id=d.id) AS n_fotos"
         " FROM diarios d JOIN obras o ON o.id=d.obra_id"
         " LEFT JOIN clientes c ON c.id=o.cliente_id"
         " LEFT JOIN obra_setores s ON s.id=d.setor_id WHERE 1=1")
    p = []
    if obra_id:
        q += " AND d.obra_id=?"; p.append(obra_id)
    if cliente_id:
        # Casa pela FK OU pelo cliente em texto livre (obras "avulsas" sem
        # cliente_id): senão o filtro subconta diários que a lista mostra.
        q += (" AND (o.cliente_id=? OR (o.cliente_id IS NULL AND o.cliente ="
              " (SELECT nome FROM clientes WHERE id=?)))")
        p.append(cliente_id); p.append(cliente_id)
    if equipe_id:
        q += " AND d.equipe_id=?"; p.append(equipe_id)
    if status:
        q += " AND d.status=?"; p.append(status)
    if data_ini:
        q += " AND d.data>=?"; p.append(data_ini)
    if data_fim:
        q += " AND d.data<=?"; p.append(data_fim)
    if pend_abertas:
        q += (" AND EXISTS (SELECT 1 FROM diario_pendencias p WHERE p.diario_id=d.id"
              " AND p.status IN ('Aberta','Em andamento'))")
    q += " ORDER BY d.data DESC, d.id DESC LIMIT ?"; p.append(limit)
    return rows_to_dict(conn.execute(q, p).fetchall())

def validar_envio_diario(conn, id_):
    """Regras obrigatórias do envio (spec). Retorna lista de faltas (vazia = ok)."""
    d = get_diario(conn, id_)
    if not d:
        return ["Diário não encontrado."]
    faltas = []
    if not d.get("obra_id"):
        faltas.append("Obra")
    if not d.get("data"):
        faltas.append("Data")
    if not (d.get("equipe_id") or (d.get("equipe_nome") or "").strip()):
        faltas.append("Equipe")
    if not (d.get("responsavel") or "").strip():
        faltas.append("Responsável pelo envio")
    if not d["servicos"]:
        faltas.append("Pelo menos 1 serviço executado")
    if not d["efetivo"]:
        faltas.append("Pelo menos 1 integrante no efetivo")
    if d.get("dds") is None:
        faltas.append("Informação sobre DDS (sim/não)")
    if d.get("epis") is None:
        faltas.append("Informação sobre EPIs (sim/não)")
    if not d.get("sem_pendencias") and not d["pendencias"]:
        faltas.append("Pendências (registre ou marque 'sem pendências')")
    if not d["fotos"]:
        faltas.append("Pelo menos 1 foto anexada")
    return faltas

def enviar_diario(conn, id_, *, quem='', versao=None, chave=None):
    from services.diarios import transicionar
    return transicionar(conn, id_, 'Enviar', quem, versao=versao, chave=chave)


def aprovar_diario(conn, id_, quem, obs="", *, versao=None, chave=None):
    from services.diarios import transicionar
    return transicionar(conn, id_, 'Aprovar', quem, obs, versao=versao, chave=chave)


def pedir_correcao_diario(conn, id_, quem, obs="", *, versao=None, chave=None):
    from services.diarios import transicionar
    return transicionar(conn, id_, 'Pedir correção', quem, obs, versao=versao, chave=chave)


def duplicar_diario(conn, id_, responsavel, *, versao=None, chave=None):
    from services.diarios import duplicar
    return duplicar(conn, id_, responsavel, versao=versao, chave=chave)


def _duplicar_diario(conn, id_, responsavel):
    """Duplica diário como novo Rascunho: data de hoje, SEM fotos e SEM
    pendências (são do dia) — conteúdo vem como base editável."""
    d = get_diario(conn, id_)
    if not d:
        raise ValidationError("Diário não encontrado.")
    form = {c: d.get(c) for c in _DIARIO_CAMPOS}
    form["data"] = hoje_br().isoformat()
    # Conferências e condições do dia anterior precisam ser preenchidas novamente.
    for campo in ('hora_inicio','hora_fim','clima','dds_tema','obs_seguranca'):
        form[campo] = ''
    for campo in ('dds','epis'):
        form[campo] = None
    for campo in ('area_isolada','trabalho_altura','plataforma','andaime','escada','houve_incidente','sem_pendencias'):
        form[campo] = 0
    efetivo = []
    for e in d['efetivo']:
        nome = e['nome']
        if e.get('funcionario_id'):
            cadastro = conn.execute('SELECT nome,status FROM funcionarios WHERE id=?',
                                    (e['funcionario_id'],)).fetchone()
            if not cadastro or cadastro['status'] != 'Ativo':
                raise ValidationError('O diário contém funcionário ausente ou inativo. Crie um novo diário e confira o efetivo atual.')
            nome = cadastro['nome']
        efetivo.append({'funcionario_id':e.get('funcionario_id'),'nome':nome,
                        'funcao':e.get('funcao_dia',''),'hora_inicio':'','hora_fim':'',
                        'obs':e.get('observacoes','')})
    novo_id = create_diario(conn, form, responsavel, commit=False)
    replace_diario_filhos(
        conn, novo_id,
        [{"descricao": s["descricao"], "local": s.get("local_especifico", ""),
          "percentual": s.get("percentual"), "obs": s.get("observacoes", "")}
         for s in d["servicos"]],
        efetivo,
        [{"material": m["material"], "quantidade": m.get("quantidade", ""),
          "unidade": m.get("unidade", ""), "cor": m.get("cor", ""),
          "obs": m.get("observacoes", "")} for m in d["materiais"]],
        [], commit=False)
    return novo_id

def delete_diario(conn, id_, quem="", *, versao=None, chave=None):
    from services.diarios import excluir
    return excluir(conn, id_, quem, versao=versao, chave=chave)

# ── FOTOS DO DIÁRIO ───────────────────────────────────────────────
def add_diario_foto(conn, diario_id, arquivo, categoria, legenda, quem, max_fotos=8, *, commit=True):
    from services.transacoes import transacao
    with transacao(conn, commit=commit):
        return _add_diario_foto(conn, diario_id, arquivo, categoria, legenda, quem, max_fotos)


def _add_diario_foto(conn, diario_id, arquivo, categoria, legenda, quem, max_fotos=8):
    from constants import DIARIO_CATEGORIAS_FOTO
    if categoria not in DIARIO_CATEGORIAS_FOTO:
        raise ValidationError('Selecione uma categoria válida para a foto.')
    legenda = str(legenda or '').strip()
    if len(legenda) > 1000:
        raise ValidationError('Use até 1.000 caracteres na legenda da foto.')
    atual = conn.execute("SELECT status FROM diarios WHERE id=?", (diario_id,)).fetchone()
    if not atual:
        raise ValidationError("Diário não encontrado.")
    # Foto só muda em Rascunho/Correção — igual ao texto. Em Enviado/Aprovado a
    # evidência fica congelada (senão dá pra trocar a prova antes/depois da aprovação).
    if atual["status"] not in ("Rascunho", "Correção"):
        raise ValidationError("Só diário em rascunho ou correção aceita fotos.")
    n = conn.execute("SELECT COUNT(*) FROM diario_fotos WHERE diario_id=?",
                     (diario_id,)).fetchone()[0]
    if n >= max_fotos:
        raise ValidationError(f"Limite de {max_fotos} fotos por diário atingido.")
    # ordem = MAX+1 (não COUNT+1): após excluir uma foto do meio, evita reusar valor.
    prox = conn.execute("SELECT COALESCE(MAX(ordem), 0) + 1 FROM diario_fotos WHERE diario_id=?",
                        (diario_id,)).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO diario_fotos (diario_id, arquivo, categoria, legenda, ordem,"
        " enviado_por, timestamp) VALUES (?,?,?,?,?,?,?)",
        (diario_id, arquivo, categoria, legenda, prox, quem, _now()))
    return cur.lastrowid

def delete_diario_foto(conn, foto_id, *, versao=None, chave=None, quem=''):
    from services.transacoes import transacao, conferir_versao, resultado_anterior, confirmar_operacao
    payload = ['excluir_foto_diario', foto_id, versao, quem]
    with transacao(conn):
        anterior = resultado_anterior(conn, chave, payload)
        if anterior is not None:
            return {**anterior, 'repetida': True}
        diario = conn.execute('SELECT d.versao FROM diarios d JOIN diario_fotos f ON f.diario_id=d.id WHERE f.id=?',
                              (foto_id,)).fetchone()
        if diario is None:
            return None
        conferir_versao(diario['versao'], versao)
        resultado = _delete_diario_foto(conn, foto_id)
        confirmar_operacao(conn, chave, payload, resultado)
        return resultado


def _delete_diario_foto(conn, foto_id):
    r = conn.execute(
        "SELECT f.*, d.status FROM diario_fotos f JOIN diarios d ON d.id=f.diario_id"
        " WHERE f.id=?", (foto_id,)).fetchone()
    if not r:
        return None
    if r["status"] not in ("Rascunho", "Correção"):
        raise ValidationError("Só diário em rascunho ou correção permite remover fotos.")
    conn.execute("DELETE FROM diario_fotos WHERE id=?", (foto_id,))
    from services.fotos_diarios import arquivo_referenciado
    return {**dict(r), 'preservar_arquivo':arquivo_referenciado(conn,r['arquivo'])}

# ── RELATÓRIO / WHATSAPP ─────────────────────────────────────────
def get_pendencias_abertas(conn, obra_id=None, limit=1000):
    q = ("SELECT p.*, d.numero AS diario_numero, d.data AS diario_data,"
         " o.nome AS obra_nome FROM diario_pendencias p"
         " JOIN diarios d ON d.id=p.diario_id JOIN obras o ON o.id=d.obra_id"
         " WHERE p.status IN ('Aberta','Em andamento')")
    p = []
    if obra_id:
        q += " AND d.obra_id=?"; p.append(obra_id)
    q += " ORDER BY d.data DESC LIMIT ?"; p.append(limit)
    return rows_to_dict(conn.execute(q, p).fetchall())

def diario_whatsapp_text(d):
    """Monta o texto pronto p/ WhatsApp a partir do dict de get_diario."""
    from brasil import data_br
    from services.relatorios_diarios import percentual_texto, ausencia_pendencias_texto
    cliente = d.get("cliente_nome") or d.get("obra_cliente_txt") or ""
    cab = d.get("obra_nome", "")
    if cliente:
        cab = f"{cliente} - {cab}" if cab else cliente
    linhas = [f"DIÁRIO DE OBRA - {cab}"
              + (f" | Equipe {d['equipe_nome']}" if d.get("equipe_nome") else ""),
              f"Situação: {d.get('status') or 'Não informada'}",
              "", "DATA:", data_br(d.get("data")) or '', "", "LOCAL:",
              " / ".join(x for x in (cliente, d.get("obra_nome"), d.get("setor_nome")) if x),
              "", "SERVIÇOS EXECUTADOS:"]
    for s in d.get("servicos", []):
        loc = f" ({s['local_especifico']})" if s.get("local_especifico") else ""
        linhas.append(f"- {s['descricao']}{loc}{percentual_texto(s.get('percentual'))}")
    if d.get("materiais"):
        linhas += ["", "MATERIAIS / CORES UTILIZADAS:"]
        for m in d["materiais"]:
            cor = f" / {m['cor']}" if m.get("cor") else ""
            qtd = f" ({m['quantidade']} {m.get('unidade', '')})" if m.get("quantidade") else ""
            linhas.append(f"- {m['material']}{cor}{qtd}")
    linhas += ["", "EFETIVO:"]
    for e in d.get("efetivo", []):
        fn = f" ({e['funcao_dia']})" if e.get("funcao_dia") else ""
        linhas.append(f"- {e['nome']}{fn}")
    if (d.get("equipamentos") or "").strip():
        linhas += ["", "EQUIPAMENTOS / FERRAMENTAS UTILIZADAS:"]
        for eq in d["equipamentos"].splitlines():
            if eq.strip():
                linhas.append(f"- {eq.strip()}")
    # dds/epis têm 3 estados: 1=Sim, 0=Não, None=não informado (rascunho).
    # Não colapsar None em "Não" — seria afirmar falso no relatório de segurança.
    def _simnao(v):
        return "Não informado" if v is None else ("Sim" if v else "Não")
    linhas += ["", "SEGURANÇA / DDS:",
               f"- DDS realizado: {_simnao(d.get('dds'))}"
               + (f" ({d['dds_tema']})" if d.get("dds_tema") else ""),
               f"- EPIs conferidos: {_simnao(d.get('epis'))}",
               f"- Área isolada/sinalizada: {'Sim' if d.get('area_isolada') else 'Não'}"]
    if d.get("obs_seguranca"):
        linhas.append(f"- Observações: {d['obs_seguranca']}")
    linhas += ["", "PENDÊNCIAS / INTERFERÊNCIAS:"]
    if d.get("pendencias"):
        for p in d["pendencias"]:
            tp = f" [{p['tipo']}]" if p.get("tipo") else ""
            prazo = f"; prazo: {data_br(p['prazo'])}" if p.get('prazo') else ''
            linhas.append(f"- {p['descricao']}{tp}{prazo}")
    else:
        linhas.append('- '+ausencia_pendencias_texto(d))
    if d.get("fotos"):
        linhas += ["", "FOTOS ANEXADAS:"]
        for i, f in enumerate(d["fotos"], 1):
            leg = f["legenda"] or f["categoria"]
            linhas.append(f"- Foto {i:02d}: {leg}")
    linhas += ["", "RESPONSÁVEL PELO ENVIO:", d.get("responsavel", "")]
    return "\n".join(linhas)
