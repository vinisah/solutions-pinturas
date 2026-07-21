"""Constantes globais — Solutions Pinturas.

Sem dependências internas (módulo folha).
"""

# ── Limites de payload e sanitização ────────────────────────────────
# 2 MiB cobre uso normal (forms + CSV pequenos). Acima disso, Flask aborta 413.
MAX_UPLOAD_BYTES = 2 * 1024 * 1024

# Limite de storage SQLite TEXT e defesa contra DoS via payload abusivo.
MAX_STR_LEN  = 500       # campos texto curto (nome, status, etc)
MAX_TEXT_LEN = 5000      # campos texto longo (observações, descrição)


# ── Rate limiting de registro público ───────────────────────────────
REGISTRO_MAX_TENTATIVAS   = 5
RATE_LIMIT_WINDOW_SECONDS = 3600  # 1 hora


# ── Dados da empresa (cabeçalho dos PDFs estilo nota fiscal) ────────
# Editável aqui (sem tabela no banco). Fonte: cadastro GK Pinturas Solutions.
EMPRESA = {
    "razao_social": "GK Pinturas Solutions Ltda",
    "nome_fantasia": "Solutions Pinturas",
    "cnpj": "54.251.758/0001-21",
    "regime": "Simples Nacional",
    "endereco": "Marechal Cândido Rondon — PR",
    "telefone": "",
    "email": "",
}


# ── Status enums ────────────────────────────────────────────────────
class PedidoItemStatus:
    """Enum espelhando valores reais de pedido_itens.status_item no DB."""
    ATENDIDO = "Atendido"
    PARCIAL  = "Parcial"
    FALTA    = "Falta"
    VALIDOS  = {"Atendido", "Parcial", "Falta"}


# ── Diário de Obras — catálogos fixos (dados vivem no código, não no banco) ──
# Listas de sugestão para preenchimento rápido no celular. Texto livre sempre
# permitido; estas opções só aceleram (datalist/select nos forms).

DIARIO_STATUS = ("Rascunho", "Enviado", "Aprovado", "Correção")
DIARIO_STATUS_AREA = ("Liberada", "Parcialmente liberada", "Não liberada")
DIARIO_CLIMA = ("", "Ensolarado", "Nublado", "Chuvoso", "Chuva parcial", "Vento forte")
DIARIO_MAX_FOTOS = 8            # limite por diário (disco da PA é pequeno)
DIARIO_FOTO_MAX_BYTES = 400_000  # ~400KB; foto é comprimida no navegador antes

DIARIO_TIPOS_PENDENCIA = (
    "Aguardando liberação de área", "Área ocupada pelo cliente",
    "Falta de material", "Falta de energia", "Chuva", "Umidade",
    "Interferência de terceiros", "Retrabalho", "Aguardando secagem",
    "Problema no substrato", "Acesso bloqueado", "Equipamento indisponível",
    "Alteração de escopo", "Serviço extra identificado", "Risco de segurança",
    "Outro",
)

DIARIO_CATEGORIAS_FOTO = (
    "Antes do serviço", "Durante a execução", "Isolamento/proteção",
    "Serviço executado", "Serviço finalizado", "Pendência/interferência",
    "Segurança/DDS", "Materiais utilizados", "Área liberada",
    "Área não liberada", "Outros",
)

DIARIO_SETOR_STATUS = ("Liberado", "Parcialmente liberado", "Não liberado", "Concluído")

# Serviços padrão por categoria (spec Solutions — pintura industrial/predial,
# pisos, impermeabilização, juntas, estruturas metálicas, telhados).
DIARIO_SERVICOS_PADRAO = {
    "Preparação": (
        "Conferência inicial das frentes liberadas", "Preparação de superfície",
        "Limpeza da área de trabalho", "Remoção de partículas soltas",
        "Raspagem de superfície", "Lavagem técnica", "Hidrojateamento",
        "Aspiração", "Correção de imperfeições",
    ),
    "Isolamento": (
        "Isolamento de piso", "Isolamento de rodapés", "Isolamento de portas",
        "Isolamento de janelas", "Isolamento de vidros", "Isolamento de tomadas",
        "Isolamento de equipamentos", "Isolamento de móveis",
        "Isolamento de máquinas", "Proteção de áreas sensíveis",
        "Conferência do isolamento",
    ),
    "Massa e correções": (
        "Aplicação de massa acrílica", "Aplicação de massa PVA",
        "Aplicação de massa corrida", "Aplicação de massa poliéster",
        "Retoques com massa acrílica", "Retoques com massa PVA",
        "Retoques em teto", "Retoques em parede", "Correção de fissuras",
        "Tratamento localizado de patologias",
    ),
    "Lixamento": (
        "Lixamento manual", "Lixamento mecânico", "Lixamento de massa",
        "Lixamento de retoques", "Lixamento de teto", "Lixamento de paredes",
        "Lixamento de estrutura metálica", "Lixamento de piso",
        "Limpeza pós-lixamento",
    ),
    "Pintura": (
        "Aplicação de fundo preparador", "Aplicação de primer",
        "Aplicação de primeira demão", "Aplicação de segunda demão",
        "Aplicação de terceira demão", "Pintura de paredes internas",
        "Pintura de paredes externas", "Pintura de fachada", "Pintura de teto",
        "Pintura de forro", "Pintura de portões", "Pintura de telhado",
        "Pintura de estrutura metálica", "Pintura de isopainéis",
        "Pintura com tinta acrílica", "Pintura com tinta emborrachada",
        "Pintura com tinta acetinada", "Pintura com tinta fosca",
        "Pintura com esmalte sintético", "Pintura com PU", "Pintura com epóxi",
        "Aplicação de verniz externo", "Retoques de pintura",
    ),
    "Piso industrial": (
        "Fresamento", "Lixamento diamantado", "Preparação de piso",
        "Aplicação de primer epóxi", "Aplicação de selador epóxi",
        "Aplicação de revestimento epóxi", "Aplicação de revestimento poliuretano",
        "Aplicação de revestimento uretano", "Aplicação de autonivelante",
        "Aplicação de piso argamassado", "Aplicação de sistema antiderrapante",
        "Tratamento de juntas de piso", "Demarcação de piso",
        "Demarcação de hidrantes", "Demarcação de estacionamento",
    ),
    "Impermeabilização": (
        "Impermeabilização de laje", "Impermeabilização de fachada",
        "Impermeabilização de juntas", "Tratamento de infiltrações",
        "Aplicação de selante", "Aplicação de produto impermeabilizante",
    ),
    "Juntas e selantes": (
        "Remoção de selante antigo", "Limpeza de junta", "Tratamento de junta",
        "Aplicação de primer em junta", "Aplicação de selante PU",
        "Aplicação de selante híbrido", "Recomposição de junta de movimentação",
        "Acabamento de junta",
    ),
    "Estrutura metálica": (
        "Lixamento de estrutura metálica", "Limpeza de estrutura metálica",
        "Aplicação de fundo anticorrosivo", "Pintura de estrutura metálica",
        "Pintura PU em estrutura metálica", "Pintura de corrimãos",
        "Pintura de guarda-corpos", "Pintura de portões metálicos",
    ),
    "Telhado": (
        "Limpeza de telhado", "Pintura de telhado", "Pintura de calhas",
        "Pintura de rufos", "Tratamento de pontos de ferrugem",
        "Aplicação de tinta na cor cerâmica",
    ),
    "Limpeza": (
        "Limpeza diária da frente de trabalho", "Organização da obra",
        "Retirada de resíduos", "Limpeza final", "Conferência final da área",
    ),
    "Segurança": (
        "DDS realizado", "Conferência de EPIs", "Isolamento de área de risco",
        "Sinalização de área", "Trabalho em altura",
        "Utilização de plataforma aérea", "Utilização de escada",
        "Utilização de andaime",
    ),
    "Revisão final": (
        "Revisão final", "Correção de pendências",
    ),
}

# Sugestões de materiais/cores (datalist — texto livre permitido).
DIARIO_MATERIAIS_SUGERIDOS = (
    "Massa acrílica", "Massa PVA", "Massa corrida", "Massa poliéster",
    "Fundo preparador", "Primer epóxi", "Selador epóxi", "Tinta acrílica",
    "Tinta emborrachada", "Tinta acetinada", "Tinta fosca", "Esmalte sintético",
    "Tinta PU", "Tinta epóxi", "Verniz externo", "Selante PU", "Selante híbrido",
    "Fita de isolamento", "Filme de isolamento", "Plástico de proteção",
    "Papelão salva piso", "Lixas", "Discos diamantados", "Thinner", "Diluente",
    "Estopa", "Quartzo", "Areia média de quartzo",
)

DIARIO_CORES_SUGERIDAS = (
    "Branco", "Branco Neve", "Branco fosco", "Branco acetinado", "Creme Branco",
    "F109", "Cinza claro", "Cinza escuro", "Cinza prata", "Cinza elefante",
    "Preto fosco", "Amarelo segurança", "Vermelho segurança", "Cerâmica",
    "Bege RAL", "Cor a definir pelo cliente",
)
