import argparse
import logging
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

from playwright.sync_api import BrowserContext, Page, sync_playwright

import config
from src.diff_date_extractor import compute_diff_summary, extract_update_norm_date
from src.mailer import send_daily_report_email
from src.normalizer import compute_text_hash, extract_normative_text, extract_pdf_text
from src.pdf_exporter import export_current_page_to_pdf, save_pdf_bytes
from src.reporter import assess_initial_load, generate_progress_report
from src.scraper import (
    IndexEntry,
    parse_option_page,
    parse_ricms_main_index,
    parse_summary_page,
)
from src.storage import StateStorage


def setup_logging() -> logging.Logger:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("robo_ricms")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        fh = logging.FileHandler(config.LOG_PATH, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


def load_page_with_retry(page: Page, url: str, logger: logging.Logger) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=config.PAGE_TIMEOUT_MS)
            page.wait_for_timeout(300)
            return page.content()
        except Exception as exc:
            last_err = exc
            wait_s = 2 ** attempt
            logger.warning(
                f"Tentativa {attempt}/{config.MAX_RETRIES} falhou para {url}: {exc}. Aguardando {wait_s}s..."
            )
            time.sleep(wait_s)
    raise RuntimeError(f"Falha ao carregar {url} após {config.MAX_RETRIES} tentativas: {last_err}")


def fetch_pdf_with_retry(url: str, logger: logging.Logger) -> bytes:
    last_err: Optional[Exception] = None
    timeout_s = max(30, int(config.PAGE_TIMEOUT_MS / 1000))
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    )
                },
            )
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.read()
        except Exception as exc:
            last_err = exc
            wait_s = 2 ** attempt
            logger.warning(
                f"Tentativa {attempt}/{config.MAX_RETRIES} falhou ao baixar PDF {url}: {exc}. "
                f"Aguardando {wait_s}s..."
            )
            time.sleep(wait_s)
    raise RuntimeError(f"Falha ao baixar PDF {url} após {config.MAX_RETRIES} tentativas: {last_err}")


def unique_pdf_path(folder: Path, filename_stem: str) -> Path:
    candidate = folder / f"{filename_stem}.pdf"
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        alt = folder / f"{filename_stem}_v{counter}.pdf"
        if not alt.exists():
            return alt
        counter += 1


def discover_all_entries(
    page: Page,
    logger: logging.Logger,
    expand_subindices: bool = True,
) -> list[IndexEntry]:
    logger.info(f"Acessando índice principal RICMS-MG: {config.INDEX_URL}")
    main_html = load_page_with_retry(page, config.INDEX_URL, logger)
    targets = parse_ricms_main_index(main_html)
    logger.info(f"Encontradas {len(targets)} páginas de versão/sumário no índice principal.")

    if not expand_subindices:
        targets = [t for t in targets if t.book_folder == "RICMS_2023/COM_Revogados_PDF"]

    expanded_targets = []
    for target in targets:
        if target.is_option_page:
            time.sleep(config.REQUEST_DELAY_SECONDS)
            opt_html = load_page_with_retry(page, target.url, logger)
            sub_targets = parse_option_page(opt_html, target.url)
            logger.info(f"Página de opções {target.url} expandida: {len(sub_targets)} sumário(s).")
            expanded_targets.extend(sub_targets)
        else:
            expanded_targets.append(target)

    seen_urls: set[str] = set()
    entries: list[IndexEntry] = []

    for target in expanded_targets:
        time.sleep(config.REQUEST_DELAY_SECONDS)
        sum_html = load_page_with_retry(page, target.url, logger)
        found = parse_summary_page(
            sum_html,
            summary_url=target.url,
            book_folder=target.book_folder,
            pdf_only=target.pdf_only,
        )
        added = 0
        for item in found:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                entries.append(item)
                added += 1
        logger.info(f"Sumário {target.book_folder} ({target.url}): +{added} documento(s).")

    logger.info(f"Total de documentos únicos descobertos no RICMS-MG: {len(entries)}")
    return entries


def write_daily_report(changes: list[dict], logger: logging.Logger) -> None:
    updated = [c for c in changes if c["type"] == "updated"]
    added = [c for c in changes if c["type"] == "new"]
    if not updated and not added:
        return

    today = datetime.now().date().isoformat()
    report_path = config.OUTPUT_DIR / f"alteracoes_{today}.md"
    lines = [f"# Alterações Detectadas no RICMS-MG ({today})\n"]
    if updated:
        lines.append("## Documentos Atualizados\n")
        for item in updated:
            lines.append(
                f"- **{item['url']}** — Data da norma: `{item['norm_date']}` "
                f"(`{item['date_source']}`) -> `{item['pdf_path']}`\n"
            )
    if added:
        lines.append("\n## Novos Documentos Incorporados ao Índice\n")
        for item in added:
            lines.append(f"- **{item['url']}** -> `{item['pdf_path']}`\n")

    report_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"Relatório de alterações salvo em: {report_path}")


def _fetch_entry_content(
    page: Page,
    entry: IndexEntry,
    logger: logging.Logger,
) -> tuple[str, str, Optional[bytes]]:
    """
    Fetch entry content (PDF bytes or HTML) and return
    (normalized_text, sha256_hash, pdf_bytes_if_direct_pdf).
    """
    if entry.is_pdf:
        pdf_bytes = fetch_pdf_with_retry(entry.url, logger)
        normalized_text = extract_pdf_text(pdf_bytes)
        if not normalized_text:
            raise RuntimeError("PDF baixado não contém texto extraível ou está vazio.")
        return normalized_text, compute_text_hash(normalized_text), pdf_bytes

    html = load_page_with_retry(page, entry.url, logger)
    normalized_text = extract_normative_text(html)
    return normalized_text, compute_text_hash(normalized_text), None


def _save_new_entry(
    page: Page,
    storage: StateStorage,
    entry: IndexEntry,
    normalized_text: str,
    new_hash: str,
    pdf_bytes: Optional[bytes],
    logger: logging.Logger,
) -> dict:
    target_dir = config.OUTPUT_DIR / entry.book_folder
    pdf_path = unique_pdf_path(target_dir, entry.base_filename)
    if pdf_bytes is not None:
        save_pdf_bytes(pdf_bytes, pdf_path)
    else:
        export_current_page_to_pdf(page, pdf_path)

    storage.upsert_page(
        url=entry.url,
        book_folder=entry.book_folder,
        base_filename=entry.base_filename,
        title=entry.title,
        content_hash=new_hash,
        normalized_text=normalized_text,
        latest_pdf_path=str(pdf_path),
        last_norm_date=None,
    )
    storage.clear_failure(entry.url)
    logger.info(f"[NOVO] {entry.url} -> {pdf_path}")
    return {"type": "new", "url": entry.url, "pdf_path": str(pdf_path)}


def _save_updated_entry(
    page: Page,
    storage: StateStorage,
    entry: IndexEntry,
    existing_record,
    normalized_text: str,
    new_hash: str,
    pdf_bytes: Optional[bytes],
    logger: logging.Logger,
) -> dict:
    norm_date, date_source = extract_update_norm_date(existing_record.normalized_text, normalized_text)
    diff_summary, _ = compute_diff_summary(existing_record.normalized_text, normalized_text)

    prev_folder = Path(existing_record.latest_pdf_path).parent
    if not prev_folder.exists() or not str(prev_folder).startswith(str(config.OUTPUT_DIR)):
        prev_folder = config.OUTPUT_DIR / existing_record.book_folder
    dated_stem = f"{existing_record.base_filename}_{norm_date}"
    new_pdf_path = unique_pdf_path(prev_folder, dated_stem)

    if pdf_bytes is not None:
        save_pdf_bytes(pdf_bytes, new_pdf_path)
    else:
        export_current_page_to_pdf(page, new_pdf_path)

    storage.record_change(
        url=entry.url,
        norm_date=norm_date,
        old_hash=existing_record.content_hash,
        new_hash=new_hash,
        pdf_path=str(new_pdf_path),
        diff_summary=diff_summary,
    )
    storage.upsert_page(
        url=entry.url,
        book_folder=existing_record.book_folder,
        base_filename=existing_record.base_filename,
        title=entry.title,
        content_hash=new_hash,
        normalized_text=normalized_text,
        latest_pdf_path=str(new_pdf_path),
        last_norm_date=norm_date,
    )
    storage.clear_failure(entry.url)
    logger.warning(
        f"[ALTERAÇÃO DETECTADA] {entry.url} | Data norma: {norm_date} ({date_source}) -> {new_pdf_path}"
    )
    return {
        "type": "updated",
        "url": entry.url,
        "norm_date": norm_date,
        "date_source": date_source,
        "pdf_path": str(new_pdf_path),
        "diff_summary": diff_summary,
    }


def _log_initial_load_assessment(assessment, logger: logging.Logger) -> None:
    logger.info(f"[VERIFICAÇÃO CARGA INICIAL] {assessment.summary_text}")
    if assessment.failures:
        for f in assessment.failures:
            logger.warning(f"  - Falha pendente: {f.url} | Motivo: {f.error_reason}")
    if assessment.missing_on_disk:
        for u in assessment.missing_on_disk:
            logger.warning(f"  - PDF ausente no disco: {u}")


def run(
    mode: str,
    limit: Optional[int],
    expand_subindices: bool,
    send_email: bool = False,
) -> int:
    logger = setup_logging()
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    storage = StateStorage(config.DB_PATH)

    if mode == "test-email":
        assessment = assess_initial_load(storage)
        send_daily_report_email(
            logger=logger,
            assessment=assessment,
            mode="test-email",
            final_status="test",
            total_discovered=assessment.total_expected or assessment.total_registered,
            pending_new_count=0,
            pending_updated_count=0,
            downloaded_count=0,
            changes=[],
            run_failures=[],
            is_test=True,
        )
        return 0

    started_at = datetime.now().isoformat(timespec="seconds")
    run_id = storage.create_run(mode=mode, started_at=started_at)

    changes: list[dict] = []
    run_failures: list[dict] = []
    pending_new_count = 0
    pending_updated_count = 0
    downloaded_count = 0
    entries: list[IndexEntry] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context: BrowserContext = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="pt-BR",
        )
        page = context.new_page()

        entries = discover_all_entries(page, logger, expand_subindices=expand_subindices)
        full_expected_urls = [e.url for e in entries]
        if limit is not None and limit > 0:
            entries = entries[:limit]
            logger.info(f"Modo limitado (--limit {limit}): considerando {len(entries)} documentos.")

        pre_assessment = assess_initial_load(storage, expected_urls=full_expected_urls)

        if mode == "verify":
            _log_initial_load_assessment(pre_assessment, logger)
            status = "success_100" if pre_assessment.is_100_percent else (
                "not_initialized" if not pre_assessment.occurred else "partial_with_errors"
            )
            report_path = generate_progress_report(
                storage=storage,
                assessment=pre_assessment,
                current_mode="verify",
            )
            storage.finish_run(
                run_id=run_id,
                total_discovered=len(entries),
                pending_count=len(pre_assessment.untracked_urls) + len(pre_assessment.failures),
                downloaded_count=pre_assessment.total_registered,
                failed_count=len(pre_assessment.failures),
                status=status,
                report_path=str(report_path),
            )
            browser.close()
            logger.info(f"Relatório de progresso salvo em: {report_path}")
            return 0 if pre_assessment.is_100_percent else 1

        if mode == "monitor":
            _log_initial_load_assessment(pre_assessment, logger)
            if not pre_assessment.occurred:
                logger.error("Carga inicial ainda não foi executada. Execute '--init' antes do '--monitor'.")
                report_path = generate_progress_report(
                    storage=storage,
                    assessment=pre_assessment,
                    current_mode="monitor",
                )
                storage.finish_run(
                    run_id=run_id,
                    total_discovered=len(entries),
                    pending_count=len(entries),
                    downloaded_count=0,
                    failed_count=0,
                    status="not_initialized",
                    report_path=str(report_path),
                )
                browser.close()
                return 1

            logger.info("Etapa 1/2: Verificando se há novas normas ou alterações...")
            to_download: list[tuple[IndexEntry, Optional[object], str, str, Optional[bytes]]] = []
            for idx, entry in enumerate(entries, start=1):
                logger.info(f"[Checagem {idx}/{len(entries)}] {entry.url}")
                try:
                    existing = storage.get_page(entry.url)
                    normalized_text, new_hash, pdf_bytes = _fetch_entry_content(page, entry, logger)

                    if existing is None:
                        pending_new_count += 1
                        to_download.append((entry, None, normalized_text, new_hash, pdf_bytes))
                    elif existing.content_hash != new_hash:
                        pending_updated_count += 1
                        to_download.append((entry, existing, normalized_text, new_hash, pdf_bytes))
                    else:
                        storage.touch_checked(entry.url)
                except Exception as exc:
                    reason = str(exc)
                    run_failures.append({"url": entry.url, "reason": reason})
                    storage.record_failure(entry.url, run_id, mode, entry.title, reason)
                    logger.error(f"Erro ao verificar {entry.url}: {reason}")
                time.sleep(config.REQUEST_DELAY_SECONDS)

            total_pending = pending_new_count + pending_updated_count
            if total_pending == 0:
                logger.info("Resultado da checagem: Não há novas normas a serem baixadas.")
            else:
                logger.info(
                    f"Resultado da checagem: Há {total_pending} norma(s) a ser(em) baixada(s) "
                    f"({pending_new_count} nova(s), {pending_updated_count} alterada(s))."
                )
                logger.info("Etapa 2/2: Salvando em PDF as novas normas/atualizações detectadas...")
                for idx, (entry, existing, normalized_text, new_hash, pdf_bytes) in enumerate(
                    to_download, start=1
                ):
                    logger.info(f"[Download {idx}/{total_pending}] {entry.url}")
                    try:
                        if pdf_bytes is None:
                            load_page_with_retry(page, entry.url, logger)
                        if existing is None:
                            res = _save_new_entry(
                                page, storage, entry, normalized_text, new_hash, pdf_bytes, logger
                            )
                        else:
                            res = _save_updated_entry(
                                page,
                                storage,
                                entry,
                                existing,
                                normalized_text,
                                new_hash,
                                pdf_bytes,
                                logger,
                            )
                        changes.append(res)
                        downloaded_count += 1
                    except Exception as exc:
                        reason = str(exc)
                        run_failures.append({"url": entry.url, "reason": reason})
                        storage.record_failure(entry.url, run_id, mode, entry.title, reason)
                        logger.error(f"Não foi possível baixar {entry.url} | Motivo: {reason}")
                    time.sleep(config.REQUEST_DELAY_SECONDS)

                logger.info(
                    f"Êxito na obtenção das novas normas: {downloaded_count} baixada(s), "
                    f"{len(run_failures)} não puderam ser baixadas."
                )

        elif mode == "init":
            for idx, entry in enumerate(entries, start=1):
                logger.info(f"[{idx}/{len(entries)}] Processando {entry.url}")
                try:
                    existing = storage.get_page(entry.url)
                    normalized_text, new_hash, pdf_bytes = _fetch_entry_content(page, entry, logger)

                    if existing is None:
                        pending_new_count += 1
                        res = _save_new_entry(
                            page, storage, entry, normalized_text, new_hash, pdf_bytes, logger
                        )
                        changes.append(res)
                        downloaded_count += 1
                    elif existing.content_hash != new_hash:
                        pending_updated_count += 1
                        res = _save_updated_entry(
                            page, storage, entry, existing, normalized_text, new_hash, pdf_bytes, logger
                        )
                        changes.append(res)
                        downloaded_count += 1
                    else:
                        storage.touch_checked(entry.url)
                        storage.clear_failure(entry.url)
                        logger.info(f"[OK - já registrado] {entry.url}")
                except Exception as exc:
                    reason = str(exc)
                    run_failures.append({"url": entry.url, "reason": reason})
                    storage.record_failure(entry.url, run_id, mode, entry.title, reason)
                    logger.error(f"Erro ao processar {entry.url} | Motivo: {reason}")
                time.sleep(config.REQUEST_DELAY_SECONDS)

        browser.close()

    if mode == "monitor" and changes:
        write_daily_report(changes, logger)

    post_assessment = assess_initial_load(storage, expected_urls=full_expected_urls)
    if run_failures:
        final_status = "partial_with_errors"
    elif mode == "monitor" and (pending_new_count + pending_updated_count) == 0:
        final_status = "no_changes"
    else:
        final_status = "success_100"

    report_path = generate_progress_report(
        storage=storage,
        assessment=post_assessment,
        current_mode=mode,
        pending_new_count=pending_new_count,
        pending_updated_count=pending_updated_count,
        downloaded_count=downloaded_count,
        run_failures=run_failures,
    )
    storage.finish_run(
        run_id=run_id,
        total_discovered=len(entries),
        pending_count=pending_new_count + pending_updated_count,
        downloaded_count=downloaded_count,
        failed_count=len(run_failures),
        status=final_status,
        report_path=str(report_path),
    )

    logger.info(
        f"Execução '{mode}' finalizada ({final_status}). "
        f"Baixadas: {downloaded_count}, Falhas: {len(run_failures)}. "
        f"Relatório: {report_path}"
    )

    if send_email:
        try:
            send_daily_report_email(
                logger=logger,
                assessment=post_assessment,
                mode=mode,
                final_status=final_status,
                total_discovered=len(entries),
                pending_new_count=pending_new_count,
                pending_updated_count=pending_updated_count,
                downloaded_count=downloaded_count,
                changes=changes,
                run_failures=run_failures,
            )
        except Exception as exc:
            logger.error(f"Falha ao enviar relatório por e-mail: {exc}")

    return 1 if run_failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Robô de coleta e monitoramento do RICMS-MG (SEFAZ-MG).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--init", action="store_true", help="Carga inicial: baixa todos os PDFs e salva baseline.")
    group.add_argument(
        "--monitor",
        action="store_true",
        help="Monitoramento diário: verifica carga, detecta alterações e gera novos PDFs.",
    )
    group.add_argument(
        "--verify",
        action="store_true",
        help="Verifica se a carga inicial ocorreu, se foi 100% exitosa e gera relatório.",
    )
    group.add_argument(
        "--test-email",
        action="store_true",
        help="Envia um e-mail de teste com o resumo atual via Amazon SES.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Limita quantidade de URLs processadas (útil para testes).")
    parser.add_argument(
        "--no-subindices",
        action="store_true",
        help="Monitora apenas o conjunto prioritário (2023 COM dispositivos revogados em PDF).",
    )
    parser.add_argument(
        "--send-email",
        action="store_true",
        help="Envia o relatório da execução por e-mail via Amazon SES.",
    )
    args = parser.parse_args()

    if args.init:
        mode = "init"
    elif args.monitor:
        mode = "monitor"
    elif args.test_email:
        mode = "test-email"
    else:
        mode = "verify"

    exit_code = run(
        mode=mode,
        limit=args.limit,
        expand_subindices=not args.no_subindices,
        send_email=args.send_email,
    )
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
