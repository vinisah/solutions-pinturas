# API interna — Solutions Pinturas

Endpoints JSON sob `/api`. Uso **interno** do próprio sistema (frontend). Todos exigem
sessão autenticada (`login_required`); alguns exigem permissão de módulo.

## Convenção de respostas
- **Lista** → array JSON puro: `[ {...}, ... ]`
- **Objeto** → objeto JSON: `{ ... }`. `search` e `notificações` usam envelope com chave própria.
- **Erro** → `{ "error": "<mensagem>" }` + status HTTP (400/403/404).
- Os formatos de **sucesso são estáveis** (consumidos por `static/js/base.js` e templates).
  Mudar exige atualizar os consumidores. Não há versionamento `/api/v1` (app interno single-tenant).

## Endpoints

| Método | Rota | Permissão | Resposta (sucesso) |
|--------|------|-----------|--------------------|
| POST | `/api/ping` | login | `{"ok": true}` |
| GET | `/api/ferramentas?limit=500` | ferramentas | `[ {id,tipo,numero_tipo,status,local,responsavel_nome,marca,observacoes,label,...} ]` |
| GET | `/api/estoque?limit=500` | estoque | `[ {id,produto,categoria,unidade,quantidade,estoque_min,preco_unit,fornecedor} ]` |
| GET | `/api/search?q=<≥2>&limit=20` | login (filtra por permissão) | `{"results":[{type,icon,label,sub,url}], "query": q, "total": n, "correcao": {de,para}\|null}` |
| GET | `/api/notificacoes` | login | `{"notificacoes":[{tipo,msg,icon,color}], "total": n}` |
| GET | `/api/dashboard/movs-por-mes?year=YYYY` | login | `[ {mes,saidas,retornos} ] (12 itens)` |
| GET | `/api/ferramenta/<id>/historico` | ferramentas | `[ {id,data_ref,destino,responsavel_nome,status,tipo_reg} ]` |
| GET | `/api/estoque/<id>/historico` | estoque | `[ {id,produto,tipo,quantidade,origem,referencia,usuario,timestamp} ]` |
| GET | `/api/ferramenta/<id>/local` | ferramentas | `{"local","status"}` · 404 `{"error":...}` |
| GET | `/api/pedidos/buscar_item?q=` | estoque | `[ {id,nome,unidade,qtd} ]` |

## Busca global (`/api/search`)
Roda sobre o índice FTS5 unificado `busca_idx` (ver seção BUSCA em `database.py`).

- **Entidades**: `ferramenta`, `estoque`, `obra`, `funcionario`, `diario`. O tipo
  só aparece se o usuário tem a permissão do módulo (mapa `BUSCA_PERM_POR_TIPO`);
  o corte é feito em SQL, então o `limit` nunca é gasto com registro invisível.
- **Ordenação**: relevância (bm25). Casar no `label` pesa ~10x casar no corpo.
- **Acento e caixa**: indiferentes — `joao`, `JOÃO` e `João` acham "João Silva".
- **Casamento**: por prefixo de palavra (`furad` → "Furadeira"). Sufixo
  (`radeira`) cai no fallback `LIKE` por substring, que também roda quando o
  SQLite não tem FTS5 compilado.
- **`total`**: total real de resultados, ignorando o `limit` — o frontend usa
  para avisar "mostrando 20 de N". `limit` tem teto de 100.
- **Curingas**: `%`, `_`, aspas e operadores do FTS5 (`AND`, `NEAR`, `*`) digitados
  pelo usuário são tratados como texto literal, nunca como sintaxe.
- **`correcao` ("Você quis dizer?")**: quando a busca não acha NADA, tenta corrigir
  erro de digitação comparando o termo com o vocabulário do índice (via `difflib`,
  biblioteca padrão — sem LLM/API, offline, nada sai da máquina). Se o termo
  corrigido acha algo, `results`/`total` já são os do termo corrigido e
  `correcao = {de, para}` avisa a tela. Senão, `correcao = null`. Corrige token a
  token e respeita o escopo de permissão (`tipos`).

## Erros comuns
- `403` — sem permissão (redirect para dashboard em rotas de página; nas APIs, bloqueado pelo decorator).
- `404` — recurso inexistente: `{"error": "..."}`.
- CSRF inválido em POST → redirect (não-API). APIs de leitura são GET.

## Exemplo
```bash
curl -b cookies.txt "https://solutionspinturas.pythonanywhere.com/api/search?q=furad"
# {"results":[{"type":"ferramenta","icon":"fa-wrench","label":"Furadeira 1","sub":"...","url":"/ferramentas"}],"query":"furad"}
```
