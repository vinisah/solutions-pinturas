# Solutions Pinturas

Sistema interno de logística e gestão de operações da Solutions Pinturas. Esta publicação reúne o código completo da versão de produção, consolidado em 2 de novembro de 2026.

## Recursos

- Dashboard executivo e navegação responsiva com temas claro e escuro.
- Ferramentas por família, numeração independente e histórico preservado.
- Movimentações, retiradas, devoluções, conferência e consulta por local.
- Manutenções e ferramentas sem recuperação destinadas a peças.
- Estoque com busca aproximada, filtros de itens críticos e cadastro com foto, marca, referência, códigos e localização.
- EPI: catálogo, fotos, entregas, devoluções, comprovantes e histórico por funcionário.
- Uniformes, kits, pedidos, obras, equipes, funcionários, diários, relatórios e custos.
- Permissões por módulo, visibilidade financeira, auditoria, Lixeira e backups.

## Estrutura

| Caminho | Responsabilidade |
| --- | --- |
| `app.py` | Inicialização Flask, configuração, sessão e middleware |
| `routes/` | Rotas HTTP por módulo |
| `services/` | Regras operacionais, transações e consultas |
| `database.py` | Esquema SQLite, migrações e persistência |
| `auth.py`, `permissoes.py` | Autenticação e autorização |
| `templates/`, `static/` | Páginas, estilos, JavaScript e marca |
| `tests/` | Testes automatizados isolados |
| `scripts/` | Backup e prévia com dados fictícios |

## Instalação local

Requer Python 3.10 ou superior e SQLite com FTS5. Em uma pasta de trabalho nova:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Abra `http://127.0.0.1:5001`. Na primeira inicialização de um banco vazio, o sistema cria o administrador. Defina `ADMIN_PASSWORD` no ambiente antes dessa inicialização ou consulte a senha aleatória exibida somente no terminal local. Não publique essa saída. Bancos já existentes mantêm suas contas.

As variáveis disponíveis estão em `.env.example`, sem valores privados. Configure-as no ambiente do processo; o arquivo não é carregado automaticamente. `AUTONOMO_DATABASE` e `AUTONOMO_UPLOADS` são nomes técnicos legados mantidos por compatibilidade.

## Produção

Configure o servidor WSGI para importar `app` de `app.py`. Mantenha banco e uploads em diretórios persistentes separados do código. Configure uma `SECRET_KEY` própria e persistente pela hospedagem; não a versionar. Sem variável de ambiente, a aplicação gera uma chave local no arquivo ignorado `.secret_key`.

Use HTTPS. `BEHIND_PROXY=1` só deve ser usado atrás do proxy reverso confiável da instalação. As migrações são aplicadas na inicialização: faça backup consistente do banco e dos uploads antes de atualizar uma instalação existente. Não substitua o banco operacional por arquivos de demonstração.

## Testes

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Os testes usam bancos temporários e credenciais geradas para o ambiente de teste. Valores literais em testes de validação de senha são exemplos sintéticos, sem acesso a qualquer instalação real. A prévia solicita sua própria senha no terminal; testes de carga exigem `LOAD_PASS` no ambiente e devem apontar exclusivamente para uma instalação de teste.

## Conteúdo privado excluído

Este repositório distribui código, testes, dependências e os recursos visuais da marca. Não inclui senhas operacionais, tokens, chaves de sessão, arquivos `.env` privados, banco de dados, contas de usuários, fotos operacionais, comprovantes, documentos, logs ou backups. A configuração de cada instalação deve permanecer fora do Git.

O histórico anterior do repositório permanece preservado. A publicação consolida os arquivos atuais em um único commit na branch `main`.
