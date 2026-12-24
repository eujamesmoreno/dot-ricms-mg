# Robô de Monitoramento RICMS-MG (SEFAZ-MG)

Coleta, baixa/exporta em `.pdf` e monitora diariamente alterações no **RICMS-MG** em `https://www.fazenda.mg.gov.br/empresas/legislacao_tributaria/ricms/`, contemplando todas as versões disponíveis (2023, 2002, 1996 e 1991), com prioridade para os arquivos **`Texto COM os dispositivos revogados: Versão em PDF`**, onde constam as adições e atualizações consolidadas.

Os arquivos `.pdf` são salvos em `output/`, organizados por versão e tipo (ex.: `RICMS_2023/COM_Revogados_PDF/`, `RICMS_2023/SEM_Revogados_PDF/`, `RICMS_2023/SEM_Revogados_HTML/`, `RICMS_2002/...`, `RICMS_1996/...`, `RICMS_1991/...`). Quando um documento sofre inclusão, alteração ou exclusão de texto, o novo `.pdf` atualizado é salvo na mesma pasta com a data da norma alteradora no nome (`<nome_base>_YYYY-MM-DD.pdf`).

## Comandos Principais

### 1. Carga Inicial Completa
Baixa todas as versões/partes disponíveis do RICMS-MG e registra a linha de base no SQLite (`data/ricms_state.db`):
```bash
.venv/bin/python -m src.main --init
```

### 2. Verificação da Carga Inicial (`--verify`)
Verifica se a carga inicial já ocorreu, se foi **100% exitosa** (conferindo banco e arquivos `.pdf` em disco) ou quais documentos falharam/estão pendentes e o **motivo**, gerando o relatório de progresso:
```bash
.venv/bin/python -m src.main --verify
```

### 3. Monitoramento Diário (`--monitor`)
Executado automaticamente pelo agendamento diário (ou manualmente). Em cada execução:
1. Verifica o status da carga inicial.
2. Varre o índice principal e as páginas filhas/PDFs monitorados para informar **se há novas normas/atualizações a serem baixadas e quantas são**, ou informar claramente que **não há novas normas a serem baixadas**.
3. Baixa as novas normas/atualizações detectadas e informa o **êxito na obtenção** (quantas foram baixadas e quantas falharam, com o motivo).
4. Atualiza o **Relatório de Progresso**.

```bash
.venv/bin/python -m src.main --monitor
```

> Opções auxiliares para testes: `--limit N` (limita a N URLs), `--no-subindices` e `--test-email`.

## Relatórios e Logs

- **Relatório de Progresso**: `logs/relatorio_progresso.md` (atualizado em toda execução `--init`, `--verify` e `--monitor`, com status da carga inicial, resumo da execução atual, falhas com motivo e histórico recente).
- **Relatório Diário de Alterações**: `output/alteracoes_YYYY-MM-DD.md` (gerado quando há novas normas ou atualizações baixadas).
- **Log de Execução**: `logs/monitor.log`.

## Execução com Docker (Recomendado para VPS)

O projeto possui `Dockerfile`, `docker-compose.yml` e um agendador integrado (`src/scheduler.py`) que executa `--init` automaticamente caso o banco ainda não exista e roda `--monitor` diariamente às **07:00** (`TZ=America/Sao_Paulo`).

```bash
# Subir em segundo plano (build + start)
docker compose up -d --build

# Acompanhar logs em tempo real
docker compose logs -f

# Executar comandos pontuais manualmente dentro do container
docker compose run --rm bot-ricms-mg python -m src.main --verify
docker compose run --rm bot-ricms-mg python -m src.main --monitor
docker compose run --rm bot-ricms-mg python -m src.main --init
docker compose run --rm bot-ricms-mg python -m src.main --test-email
```

Os dados persistentes ficam mapeados nos volumes locais `./data`, `./logs` e `./output`.

## Módulo DOE-MG (Jornal Minas Gerais)

Monitora e captura a íntegra do **Diário do Executivo** do **Jornal Minas Gerais** (`https://www.jornalminasgerais.mg.gov.br/edicao-do-dia`), via API pública REST v1 (`Autenticacao/Autenticar` anônimo `usuarioPortal`, `Jornal/ListarEdicoesParaCalendario` com cache mensal e `Jornal/ObterEdicaoPorDataPublicacao`).

> Compatibilidade histórica: edições de 2021–2023 chegam encapsuladas em envelope PKCS#7/CMS (`DER`) e ocasionalmente com aviso PHP antes do `%PDF-`; `unwrap_pdf_bytes()` extrai o PDF limpo automaticamente.

- **Janela histórica:** `2021-12-22` até `2026-12-22` (5 anos).
- **Alvos normativos:** **RICMS-MG (Decreto nº 48.589/2023 e Decreto nº 43.080/2002)** e **UFEMG (Unidade Fiscal do Estado de Minas Gerais)**.
- **Saída:** `output/doe/YYYY/MM/DD/mg_YYYY-MM-DD_<tipo>_<edicao>_executivo.pdf`
- **Estado:** tabelas `doe_*` no SQLite `data/ricms_state.db`.
- **Isolamento:** desativado por padrão (`DOE_ENABLED=false`, `DOE_SEND_EMAIL=false`) até validação operacional; erros no ciclo DOE não interrompem o monitoramento RICMS.

```bash
python -m src.doe.main --doe-init
python -m src.doe.main --date 2026-12-22
python -m src.doe.main --doe-backfill --from-date 2021-12-22 --to-date 2026-12-22 --limit 5
python -m src.doe.main --doe-classify
python -m src.doe.main --doe-verify
```

## Agendamento na VPS (24/12/2026)

- `MONITOR_TIME` escalonado para **`05:00`** (slot isolado para bot grande; era `07:00`).
- **Pendências P1 extraídas do DOE local (24/12/2026):** LEI:13 (`2026-12-15`) e PORTARIA:525 (`2026-12-16`) — recortados em `output/ricms/raw/doe_p1_*.pdf`, estruturados no pipeline (`NATIVE`, `0` OCR) e **defasagens P1 zeradas (`0`)**.
