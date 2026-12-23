import argparse
import logging
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import config
from src.doe.classifier import classify_blocks
from src.doe.pdf_inspector import inspect_pdf_bytes
from src.doe.scraper import BatchAbortError, DiscoveredEdition, JornalMgClient
from src.doe.segmenter import segment_pdf
from src.doe.storage import DoeStorage

DEFAULT_BACKFILL_START = "2021-12-22"
DEFAULT_LOOKBACK_DAYS = 3


def _doe_output_dir() -> Path:
    return Path(getattr(config, "DOE_OUTPUT_DIR", config.OUTPUT_DIR / "doe"))


def _resolve_doe_path(raw_path: Optional[str]) -> Optional[Path]:
    """Resolve a stored DOE file path across host and container environments."""
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.exists():
        return p
    norm = raw_path.replace("\\", "/")
    marker = "/output/doe/"
    if marker in norm:
        rel = norm.split(marker, 1)[1]
        cand = _doe_output_dir() / rel
        if cand.exists():
            return cand
    return p


def _doe_db_path() -> Path:
    return Path(getattr(config, "DOE_DB_PATH", config.DB_PATH))


def _backfill_start_str() -> str:
    return str(getattr(config, "DOE_BACKFILL_START", DEFAULT_BACKFILL_START))


def _lookback_days() -> int:
    return int(getattr(config, "DOE_LOOKBACK_DAYS", DEFAULT_LOOKBACK_DAYS))


def setup_doe_logging() -> logging.Logger:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("robo_doe")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] [DOE] %(message)s")
        fh = logging.FileHandler(config.LOG_DIR / "doe_monitor.log", encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


def parse_cli_date(raw: str) -> date:
    s = raw.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return date.fromisoformat(s)
    if re.match(r"^\d{2}/\d{2}/\d{4}$", s):
        return datetime.strptime(s, "%d/%m/%Y").date()
    raise ValueError(f"Data inválida: '{raw}'. Use YYYY-MM-DD ou DD/MM/YYYY.")


def _safe_filename_part(val: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", val).strip("_") or "sem_num"


def build_doe_pdf_path(
    output_dir: Path,
    uf: str,
    pub_date: str,
    edition_type: str,
    edition_number: str,
    section_name: str = "executivo",
) -> Path:
    year, month, day = pub_date.split("-")
    folder = output_dir / year / month / day
    stem = f"{uf.lower()}_{pub_date}_{edition_type}_{_safe_filename_part(edition_number)}_{section_name}"
    candidate = folder / f"{stem}.pdf"
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        alt = folder / f"{stem}_v{counter}.pdf"
        if not alt.exists():
            return alt
        counter += 1


def _process_discovered_edition(
    uf: str,
    pub_date: str,
    disc: DiscoveredEdition,
    storage: DoeStorage,
    client: JornalMgClient,
    output_dir: Path,
    logger: logging.Logger,
) -> str:
    ed_rec = storage.upsert_pending_edition(
        uf, pub_date, disc.edition_type, disc.edition_number, "executivo", disc.source_url
    )
    if ed_rec.status == "capturado" and ((_p := _resolve_doe_path(ed_rec.latest_file_path)) and _p.exists()):
        logger.info(f"[SKIP - já capturado] {pub_date} ({disc.edition_type}, ed={ed_rec.edition_number})")
        return "skipped"
    try:
        pdf_bytes = client.download_pdf(pub_date, disc.id_caderno_principal)
        inspection = inspect_pdf_bytes(pdf_bytes)
        real_ed_num = disc.edition_number or inspection.edition_number
        dest_path = build_doe_pdf_path(output_dir, uf, pub_date, disc.edition_type, real_ed_num, "executivo")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(pdf_bytes)
        _, ver = storage.mark_edition_captured(
            ed_rec.id,
            real_ed_num,
            str(dest_path),
            inspection.file_sha256,
            inspection.text_sha256,
            int(inspection.is_scanned),
            inspection.page_count,
            inspection.text_chars,
        )
        logger.info(
            f"[CAPTURADO v{ver}] {pub_date} ({disc.edition_type}, ed={real_ed_num}, "
            f"pags={inspection.page_count}, scanned={inspection.is_scanned}) -> {dest_path}"
        )
        return "captured"
    except BatchAbortError as exc:
        storage.mark_edition_failed(ed_rec.id, str(exc))
        logger.error(f"[ABORTAR LOTE] {pub_date} ({disc.edition_type}): {exc}")
        raise
    except Exception as exc:
        storage.mark_edition_failed(ed_rec.id, str(exc))
        logger.error(f"[FALHA EDIÇÃO] {pub_date} ({disc.edition_type}): {exc}")
        return "failed"


def process_single_date(
    uf: str,
    target_date: date,
    storage: DoeStorage,
    client: JornalMgClient,
    output_dir: Path,
    logger: logging.Logger,
    today_date: Optional[date] = None,
) -> tuple[int, int, int]:
    iso_dt = target_date.isoformat()
    is_today = target_date == (today_date or date.today())
    if storage.get_date(uf, iso_dt) is None:
        storage.upsert_date(uf, iso_dt, "pendente")
    try:
        discovery = client.discover_date(target_date)
    except BatchAbortError as exc:
        storage.upsert_date(uf, iso_dt, "falha", error_reason=str(exc), increment_retry=True)
        raise
    except Exception as exc:
        storage.upsert_date(uf, iso_dt, "falha", error_reason=str(exc), increment_retry=True)
        logger.error(f"[FALHA DATA] {iso_dt}: {exc}")
        return 0, 0, 1
    if discovery.status == "sem edição":
        storage.upsert_date(uf, iso_dt, "pendente" if is_today else "sem edição", editions_found=0)
        return 0, 0 if is_today else 1, 0
    storage.upsert_date(uf, iso_dt, "descoberta", editions_found=len(discovery.editions))
    cap = fail = 0
    for disc in discovery.editions:
        outcome = _process_discovered_edition(uf, iso_dt, disc, storage, client, output_dir, logger)
        if outcome == "captured":
            cap += 1
        elif outcome == "failed":
            fail += 1
    return cap, 0, fail


def run_init(uf: str = "") -> int:
    uf = (uf or getattr(config, "DOE_UF", config.BOT_UF)).lower()
    logger = setup_doe_logging()
    storage = DoeStorage(_doe_db_path())
    _doe_output_dir().mkdir(parents=True, exist_ok=True)
    if not JornalMgClient().ping():
        raise RuntimeError("Falha ao validar API v1 do Jornal Minas Gerais.")
    logger.info(f"DOE init OK | uf={uf} | db={storage.db_path} | out={_doe_output_dir()}")
    return 0


def run_verify(uf: str = "") -> int:
    uf = (uf or getattr(config, "DOE_UF", config.BOT_UF)).lower()
    logger = setup_doe_logging()
    storage = DoeStorage(_doe_db_path())
    counts = storage.summary_counts(uf)
    missing = sum(
        1
        for ed in storage.list_editions_by_status(uf, ("capturado",))
        if not ((_p := _resolve_doe_path(ed.latest_file_path)) and _p.exists())
    )
    logger.info(
        f"DOE verify | uf={uf} | dates={counts['dates_total']} | captured={counts['editions_captured']} | "
        f"failed={counts['editions_failed']} | versions={counts['versions_total']} | missing_files={missing}"
    )
    return 1 if missing else 0


def run_classify(uf: str = "") -> int:
    uf = (uf or getattr(config, "DOE_UF", config.BOT_UF)).lower()
    logger = setup_doe_logging()
    storage = DoeStorage(_doe_db_path())
    for ed in storage.list_editions_by_status(uf, ("capturado",)):
        if not ((_p := _resolve_doe_path(ed.latest_file_path)) and _p.exists()):
            continue
        seg = segment_pdf(_resolve_doe_path(ed.latest_file_path))
        classified = classify_blocks(seg.norms)
        vers = storage.list_versions(ed.id)
        ver_num = vers[-1].version_number if vers else 1
        rows = [
            {
                "classification": c.classification,
                "norm_type": c.norm_type,
                "norm_identifier": c.norm_identifier,
                "start_page": c.start_page,
                "end_page": c.end_page,
                "segmentation_status": c.segmentation_status,
                "matched_terms": ";".join(c.matched_terms),
                "matched_action": c.matched_action,
                "action_distance": c.action_distance,
                "context_snippet": c.context_snippet,
                "needs_human_review": c.needs_human_review,
            }
            for c in classified
            if c.classification != "nao_relevante"
        ]
        storage.replace_norm_matches(ed.id, ver_num, rows)
        logger.info(f"[CLASSIFICADO] {ed.pub_date} ed={ed.edition_number} -> {len(rows)} ocorrências")
    return 0


def run_date(target_date: date, uf: str = "") -> int:
    uf = (uf or getattr(config, "DOE_UF", config.BOT_UF)).lower()
    logger = setup_doe_logging()
    storage = DoeStorage(_doe_db_path())
    client = JornalMgClient()
    run_id = storage.create_run("date", target_date.isoformat(), target_date.isoformat())
    cap = no_ed = fail = 0
    status = "success"
    try:
        cap, no_ed, fail = process_single_date(uf, target_date, storage, client, _doe_output_dir(), logger)
        if fail:
            status = "partial_with_errors"
    except BatchAbortError:
        fail += 1
        status = "aborted_rate_limit_or_block"
    finally:
        storage.finish_run(run_id, 1, cap, no_ed, 0, fail, status)
    return 1 if fail else 0


def run_backfill(from_date: date, to_date: date, uf: str = "", limit: Optional[int] = None) -> int:
    uf = (uf or getattr(config, "DOE_UF", config.BOT_UF)).lower()
    logger = setup_doe_logging()
    storage = DoeStorage(_doe_db_path())
    client = JornalMgClient()
    targets: list[date] = []
    cur = from_date
    while cur <= to_date:
        ex = storage.get_date(uf, cur.isoformat())
        if ex is None or ex.status in ("pendente", "falha"):
            targets.append(cur)
        cur += timedelta(days=1)
    if limit and limit > 0:
        targets = targets[:limit]
    run_id = storage.create_run(
        "backfill",
        targets[0].isoformat() if targets else "",
        targets[-1].isoformat() if targets else "",
    )
    tc = tn = tf = 0
    status = "success"
    try:
        for dt in targets:
            c, ne, f = process_single_date(uf, dt, storage, client, _doe_output_dir(), logger)
            tc += c
            tn += ne
            tf += f
        if tf:
            status = "partial_with_errors"
    except BatchAbortError:
        tf += 1
        status = "aborted_rate_limit_or_block"
    finally:
        storage.finish_run(run_id, len(targets), tc, tn, 0, tf, status)
    return 1 if tf else 0


def run_monitor(uf: str = "", today_date: Optional[date] = None) -> int:
    today_ref = today_date or date.today()
    start_dt = max(date.fromisoformat(_backfill_start_str()), today_ref - timedelta(days=max(0, _lookback_days())))
    return run_backfill(start_dt, today_ref, uf=uf)


def main() -> None:
    parser = argparse.ArgumentParser(description="Módulo DOE-MG (Jornal Minas Gerais API v1).")
    group = parser.add_mutually_exclusive_group(required=True)
    for flag in ("--doe-init", "--doe-monitor", "--doe-backfill", "--doe-verify", "--doe-classify"):
        group.add_argument(flag, action="store_true")
    group.add_argument("--date", type=str)
    parser.add_argument("--from-date", type=str, default=DEFAULT_BACKFILL_START)
    parser.add_argument("--to-date", type=str, default=date.today().isoformat())
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.doe_init:
        code = run_init()
    elif args.doe_verify:
        code = run_verify()
    elif args.doe_classify:
        code = run_classify()
    elif args.doe_monitor:
        code = run_monitor()
    elif args.doe_backfill:
        code = run_backfill(parse_cli_date(args.from_date), parse_cli_date(args.to_date), limit=args.limit or None)
    else:
        code = run_date(parse_cli_date(args.date))
    sys.exit(code)


if __name__ == "__main__":
    main()
