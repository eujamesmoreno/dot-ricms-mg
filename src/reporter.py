from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import config
from src.storage import FailedDownload, StateStorage


@dataclass
class InitialLoadAssessment:
    occurred: bool
    is_100_percent: bool
    total_registered: int
    total_expected: int
    missing_on_disk: list[str]
    untracked_urls: list[str]
    failures: list[FailedDownload]
    summary_text: str


def assess_initial_load(
    storage: StateStorage,
    expected_urls: Optional[list[str]] = None,
) -> InitialLoadAssessment:
    """
    Evaluate whether the initial load occurred, whether it was 100% successful,
    and list any missing or failed norms with their reasons.
    """
    pages = storage.list_all_pages()
    last_init = storage.get_last_run(mode="init")
    failures = storage.list_failures()

    if not pages and last_init is None:
        return InitialLoadAssessment(
            occurred=False,
            is_100_percent=False,
            total_registered=0,
            total_expected=len(expected_urls) if expected_urls else 0,
            missing_on_disk=[],
            untracked_urls=expected_urls or [],
            failures=failures,
            summary_text="Carga inicial ainda NÃO ocorreu (nenhuma norma registrada no banco).",
        )

    registered_urls = {p.url for p in pages}
    missing_on_disk = [p.url for p in pages if not Path(p.latest_pdf_path).exists()]
    untracked_urls = [u for u in (expected_urls or []) if u not in registered_urls]
    total_expected = len(expected_urls) if expected_urls else (len(pages) + len(failures))

    has_issues = bool(failures or missing_on_disk or untracked_urls)
    if last_init and last_init.failed_count > 0 and not has_issues:
        has_issues = True

    is_100 = not has_issues and len(pages) > 0
    if is_100:
        summary = (
            f"Carga inicial OCORREU e foi 100% EXITOSA "
            f"({len(pages)}/{total_expected} normas baixadas e verificadas em disco)."
        )
    else:
        parts = [f"Carga inicial OCORREU, porém NÃO foi 100% exitosa ({len(pages)}/{total_expected} registradas)."]
        if failures:
            parts.append(f"{len(failures)} falha(s) registrada(s).")
        if untracked_urls:
            parts.append(f"{len(untracked_urls)} URL(s) do índice ainda não baixada(s).")
        if missing_on_disk:
            parts.append(f"{len(missing_on_disk)} PDF(s) ausente(s) no disco.")
        summary = " ".join(parts)

    return InitialLoadAssessment(
        occurred=True,
        is_100_percent=is_100,
        total_registered=len(pages),
        total_expected=total_expected,
        missing_on_disk=missing_on_disk,
        untracked_urls=untracked_urls,
        failures=failures,
        summary_text=summary,
    )


def generate_progress_report(
    storage: StateStorage,
    assessment: InitialLoadAssessment,
    current_mode: str,
    pending_new_count: int = 0,
    pending_updated_count: int = 0,
    downloaded_count: int = 0,
    run_failures: Optional[list[dict]] = None,
    report_path: Optional[Path] = None,
) -> Path:
    """
    Generate a human-readable Markdown progress report covering:
    1. Initial load verification status
    2. Current scheduled/manual run result (pending, downloaded, failed + reasons)
    3. Recent execution history and open failures
    """
    target_path = report_path or (config.LOG_DIR / "relatorio_progresso.md")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    run_failures = run_failures or []

    lines: list[str] = [
        "# Relatório de Progresso — Robô RICMS-MG",
        f"\nAtualizado em: `{now_str}` | Modo da execução: `{current_mode}`\n",
        "## 1. Verificação da Carga Inicial",
        f"- **Status**: {assessment.summary_text}",
        f"- **Normas registradas**: {assessment.total_registered} / {assessment.total_expected}",
    ]

    if assessment.untracked_urls:
        lines.append(f"- **URLs do índice ainda não baixadas ({len(assessment.untracked_urls)})**:")
        for u in assessment.untracked_urls[:20]:
            lines.append(f"  - `{u}` (não processada na carga inicial ou adicionada após a última carga)")
        if len(assessment.untracked_urls) > 20:
            lines.append(f"  - ... e mais {len(assessment.untracked_urls) - 20} URL(s)")

    if assessment.missing_on_disk:
        lines.append(f"- **PDFs ausentes no disco ({len(assessment.missing_on_disk)})**:")
        for u in assessment.missing_on_disk[:20]:
            lines.append(f"  - `{u}` (arquivo PDF removido ou não encontrado no caminho esperado)")

    if assessment.failures:
        lines.append(f"- **Normas com falha de download ({len(assessment.failures)})**:")
        for f in assessment.failures:
            lines.append(f"  - `{f.url}` ({f.title}) — **Motivo**: `{f.error_reason}`")

    lines.append("\n## 2. Resultado da Execução Atual")
    total_pending = pending_new_count + pending_updated_count
    if current_mode == "verify":
        lines.append("- Execução exclusiva de verificação da carga inicial e integridade.")
    elif current_mode == "monitor":
        if total_pending == 0:
            lines.append("- **Novas normas / atualizações**: Não há novas normas a serem baixadas.")
        else:
            lines.append(
                f"- **Novas normas / atualizações detectadas**: **{total_pending}** "
                f"({pending_new_count} nova(s) no índice, {pending_updated_count} alterada(s))."
            )
            lines.append(f"- **Baixadas com êxito**: {downloaded_count}")
            lines.append(f"- **Não puderam ser baixadas**: {len(run_failures)}")
    elif current_mode == "init":
        lines.append(f"- **Normas pendentes identificadas**: {total_pending}")
        lines.append(f"- **Baixadas com êxito**: {downloaded_count}")
        lines.append(f"- **Não puderam ser baixadas**: {len(run_failures)}")

    if run_failures:
        lines.append("\n### Falhas nesta execução")
        for err in run_failures:
            lines.append(f"- `{err['url']}` — **Motivo**: `{err['reason']}`")

    recent_runs = storage.list_recent_runs(limit=10)
    if recent_runs:
        lines.append("\n## 3. Histórico Recente de Execuções")
        lines.append("| ID | Modo | Início | Status | Descobertas | Pendentes | Baixadas | Falhas |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for r in recent_runs:
            lines.append(
                f"| {r.id} | `{r.mode}` | {r.started_at} | `{r.status}` | "
                f"{r.total_discovered} | {r.pending_count} | {r.downloaded_count} | {r.failed_count} |"
            )

    target_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target_path
