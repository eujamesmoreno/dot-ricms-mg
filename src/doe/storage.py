import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class DoeDateRecord:
    id: int
    uf: str
    pub_date: str
    status: str
    editions_found: int
    error_reason: str
    retry_count: int
    discovered_at: str
    checked_at: str
    updated_at: str


@dataclass
class DoeEditionRecord:
    id: int
    uf: str
    pub_date: str
    edition_type: str
    edition_number: str
    section_name: str
    source_format: str
    source_url: str
    latest_file_path: str
    latest_raw_html_path: str
    latest_file_sha256: str
    latest_text_sha256: str
    is_scanned: int
    page_count: int
    text_chars: int
    status: str
    error_reason: str
    retry_count: int
    discovered_at: str
    captured_at: str
    updated_at: str


@dataclass
class DoeVersionRecord:
    id: int
    edition_id: int
    version_number: int
    file_sha256: str
    raw_html_sha256: str
    text_sha256: str
    file_path: str
    raw_html_path: str
    captured_at: str


class DoeStorage:
    """SQLite persistence for DOE tables without modifying RICMS tables."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS doe_dates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uf TEXT NOT NULL DEFAULT '',
                    pub_date TEXT NOT NULL,
                    status TEXT NOT NULL,
                    editions_found INTEGER NOT NULL DEFAULT 0,
                    error_reason TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    discovered_at TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    UNIQUE(uf, pub_date)
                );

                CREATE TABLE IF NOT EXISTS doe_editions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uf TEXT NOT NULL DEFAULT '',
                    pub_date TEXT NOT NULL,
                    edition_type TEXT NOT NULL DEFAULT '',
                    edition_number TEXT NOT NULL DEFAULT '',
                    section_name TEXT NOT NULL DEFAULT '',
                    source_format TEXT NOT NULL DEFAULT 'pdf',
                    source_url TEXT NOT NULL DEFAULT '',
                    latest_file_path TEXT NOT NULL DEFAULT '',
                    latest_raw_html_path TEXT NOT NULL DEFAULT '',
                    latest_file_sha256 TEXT NOT NULL DEFAULT '',
                    latest_text_sha256 TEXT NOT NULL DEFAULT '',
                    is_scanned INTEGER NOT NULL DEFAULT 0,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    text_chars INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    error_reason TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    discovered_at TEXT NOT NULL DEFAULT '',
                    captured_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    UNIQUE(uf, pub_date, edition_type, edition_number, section_name)
                );

                CREATE TABLE IF NOT EXISTS doe_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    edition_id INTEGER NOT NULL,
                    version_number INTEGER NOT NULL,
                    file_sha256 TEXT NOT NULL DEFAULT '',
                    raw_html_sha256 TEXT NOT NULL DEFAULT '',
                    text_sha256 TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    raw_html_path TEXT NOT NULL DEFAULT '',
                    captured_at TEXT NOT NULL,
                    UNIQUE(edition_id, version_number),
                    FOREIGN KEY (edition_id) REFERENCES doe_editions(id)
                );

                CREATE TABLE IF NOT EXISTS doe_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    batch_start_date TEXT NOT NULL DEFAULT '',
                    batch_end_date TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '',
                    total_targeted INTEGER NOT NULL DEFAULT 0,
                    captured_count INTEGER NOT NULL DEFAULT 0,
                    no_edition_count INTEGER NOT NULL DEFAULT 0,
                    no_section_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS doe_norm_matches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    edition_id INTEGER NOT NULL,
                    version_number INTEGER NOT NULL DEFAULT 1,
                    classification TEXT NOT NULL,
                    norm_type TEXT NOT NULL DEFAULT '',
                    norm_identifier TEXT NOT NULL DEFAULT '',
                    start_page INTEGER NOT NULL DEFAULT 0,
                    end_page INTEGER NOT NULL DEFAULT 0,
                    segmentation_status TEXT NOT NULL DEFAULT 'ok',
                    matched_terms TEXT NOT NULL DEFAULT '',
                    matched_action TEXT NOT NULL DEFAULT '',
                    action_distance INTEGER,
                    context_snippet TEXT NOT NULL DEFAULT '',
                    needs_human_review INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (edition_id) REFERENCES doe_editions(id)
                );
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def get_date(self, uf: str, pub_date: str) -> Optional[DoeDateRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM doe_dates WHERE uf = ? AND pub_date = ?",
                (uf, pub_date),
            ).fetchone()
            return DoeDateRecord(**dict(row)) if row else None

    def upsert_date(
        self,
        uf: str,
        pub_date: str,
        status: str,
        editions_found: int = 0,
        error_reason: str = "",
        increment_retry: bool = False,
    ) -> None:
        now = self._now()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT retry_count, discovered_at FROM doe_dates WHERE uf = ? AND pub_date = ?",
                (uf, pub_date),
            ).fetchone()
            retry_count = (existing["retry_count"] if existing else 0) + (1 if increment_retry else 0)
            discovered_at = (
                existing["discovered_at"]
                if existing and existing["discovered_at"]
                else (now if status == "descoberta" else "")
            )
            conn.execute(
                """
                INSERT INTO doe_dates (
                    uf, pub_date, status, editions_found, error_reason,
                    retry_count, discovered_at, checked_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uf, pub_date) DO UPDATE SET
                    status = excluded.status,
                    editions_found = excluded.editions_found,
                    error_reason = excluded.error_reason,
                    retry_count = excluded.retry_count,
                    discovered_at = CASE
                        WHEN doe_dates.discovered_at != '' THEN doe_dates.discovered_at
                        ELSE excluded.discovered_at
                    END,
                    checked_at = excluded.checked_at,
                    updated_at = excluded.updated_at
                """,
                (uf, pub_date, status, editions_found, error_reason, retry_count, discovered_at, now, now),
            )

    def list_dates_by_status(self, uf: str, statuses: tuple[str, ...]) -> list[DoeDateRecord]:
        placeholders = ",".join("?" for _ in statuses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM doe_dates WHERE uf = ? AND status IN ({placeholders}) ORDER BY pub_date ASC",
                (uf, *statuses),
            ).fetchall()
            return [DoeDateRecord(**dict(r)) for r in rows]

    def get_last_resolved_date(self, uf: str, min_date: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT MAX(pub_date) AS max_dt
                FROM doe_dates
                WHERE uf = ? AND pub_date >= ? AND status IN ('descoberta', 'sem edição')
                """,
                (uf, min_date),
            ).fetchone()
            return row["max_dt"] if row and row["max_dt"] else None

    def find_edition(
        self,
        uf: str,
        pub_date: str,
        edition_type: str,
        section_name: str,
        source_url: str,
        edition_number: str = "",
    ) -> Optional[DoeEditionRecord]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM doe_editions
                WHERE uf = ? AND pub_date = ? AND edition_type = ? AND section_name = ?
                  AND (source_url = ? OR (? != '' AND edition_number = ?))
                LIMIT 1
                """,
                (uf, pub_date, edition_type, section_name, source_url, edition_number, edition_number),
            ).fetchone()
            return DoeEditionRecord(**dict(row)) if row else None

    def upsert_pending_edition(
        self,
        uf: str,
        pub_date: str,
        edition_type: str,
        provisional_edition_number: str,
        section_name: str,
        source_url: str,
    ) -> DoeEditionRecord:
        existing = self.find_edition(
            uf=uf,
            pub_date=pub_date,
            edition_type=edition_type,
            section_name=section_name,
            source_url=source_url,
            edition_number=provisional_edition_number,
        )
        if existing:
            return existing

        now = self._now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO doe_editions (
                    uf, pub_date, edition_type, edition_number, section_name,
                    source_format, source_url, status, discovered_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'pdf', ?, 'pendente', ?, ?)
                ON CONFLICT(uf, pub_date, edition_type, edition_number, section_name) DO UPDATE SET
                    source_url = excluded.source_url,
                    updated_at = excluded.updated_at
                """,
                (
                    uf,
                    pub_date,
                    edition_type,
                    provisional_edition_number,
                    section_name,
                    source_url,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT * FROM doe_editions
                WHERE uf = ? AND pub_date = ? AND edition_type = ? AND edition_number = ? AND section_name = ?
                """,
                (uf, pub_date, edition_type, provisional_edition_number, section_name),
            ).fetchone()
            return DoeEditionRecord(**dict(row))

    def mark_edition_captured(
        self,
        edition_id: int,
        real_edition_number: str,
        file_path: str,
        file_sha256: str,
        text_sha256: str,
        is_scanned: int,
        page_count: int,
        text_chars: int,
    ) -> tuple[DoeEditionRecord, int]:
        """Update edition as captured and insert immutable version if hash is new."""
        now = self._now()
        with self._connect() as conn:
            current = conn.execute("SELECT * FROM doe_editions WHERE id = ?", (edition_id,)).fetchone()
            if not current:
                raise ValueError(f"Edition id={edition_id} não encontrada.")

            target_ed_num = real_edition_number or current["edition_number"]

            dup = conn.execute(
                """
                SELECT id FROM doe_editions
                WHERE uf = ? AND pub_date = ? AND edition_type = ? AND edition_number = ? AND section_name = ? AND id != ?
                """,
                (
                    current["uf"],
                    current["pub_date"],
                    current["edition_type"],
                    target_ed_num,
                    current["section_name"],
                    edition_id,
                ),
            ).fetchone()
            if dup:
                canonical_id = dup["id"]
                conn.execute("DELETE FROM doe_editions WHERE id = ?", (edition_id,))
                edition_id = canonical_id

            existing_ver = conn.execute(
                "SELECT version_number FROM doe_versions WHERE edition_id = ? AND file_sha256 = ?",
                (edition_id, file_sha256),
            ).fetchone()

            if existing_ver:
                version_number = int(existing_ver["version_number"])
            else:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM doe_versions WHERE edition_id = ?",
                    (edition_id,),
                ).fetchone()
                version_number = int(max_row["max_v"]) + 1
                conn.execute(
                    """
                    INSERT INTO doe_versions (
                        edition_id, version_number, file_sha256, raw_html_sha256,
                        text_sha256, file_path, raw_html_path, captured_at
                    )
                    VALUES (?, ?, ?, '', ?, ?, '', ?)
                    """,
                    (edition_id, version_number, file_sha256, text_sha256, file_path, now),
                )

            conn.execute(
                """
                UPDATE doe_editions
                SET edition_number = ?,
                    latest_file_path = ?,
                    latest_file_sha256 = ?,
                    latest_text_sha256 = ?,
                    is_scanned = ?,
                    page_count = ?,
                    text_chars = ?,
                    status = 'capturado',
                    error_reason = '',
                    captured_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    target_ed_num,
                    file_path,
                    file_sha256,
                    text_sha256,
                    is_scanned,
                    page_count,
                    text_chars,
                    now,
                    now,
                    edition_id,
                ),
            )
            updated = conn.execute("SELECT * FROM doe_editions WHERE id = ?", (edition_id,)).fetchone()
            return DoeEditionRecord(**dict(updated)), version_number

    def mark_edition_failed(self, edition_id: int, error_reason: str) -> None:
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE doe_editions
                SET status = 'falha',
                    error_reason = ?,
                    retry_count = retry_count + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (error_reason, now, edition_id),
            )

    def list_editions_by_status(self, uf: str, statuses: tuple[str, ...]) -> list[DoeEditionRecord]:
        placeholders = ",".join("?" for _ in statuses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM doe_editions WHERE uf = ? AND status IN ({placeholders}) ORDER BY pub_date ASC, id ASC",
                (uf, *statuses),
            ).fetchall()
            return [DoeEditionRecord(**dict(r)) for r in rows]

    def list_versions(self, edition_id: int) -> list[DoeVersionRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM doe_versions WHERE edition_id = ? ORDER BY version_number ASC",
                (edition_id,),
            ).fetchall()
            return [DoeVersionRecord(**dict(r)) for r in rows]

    def create_run(self, mode: str, batch_start_date: str = "", batch_end_date: str = "") -> int:
        now = self._now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO doe_runs (mode, batch_start_date, batch_end_date, started_at, status)
                VALUES (?, ?, ?, ?, 'running')
                """,
                (mode, batch_start_date, batch_end_date, now),
            )
            return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        total_targeted: int,
        captured_count: int,
        no_edition_count: int,
        no_section_count: int,
        failed_count: int,
        status: str,
    ) -> None:
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE doe_runs
                SET finished_at = ?,
                    total_targeted = ?,
                    captured_count = ?,
                    no_edition_count = ?,
                    no_section_count = ?,
                    failed_count = ?,
                    status = ?
                WHERE id = ?
                """,
                (
                    now,
                    total_targeted,
                    captured_count,
                    no_edition_count,
                    no_section_count,
                    failed_count,
                    status,
                    run_id,
                ),
            )

    def replace_norm_matches(
        self,
        edition_id: int,
        version_number: int,
        matches: list[dict],
    ) -> None:
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM doe_norm_matches WHERE edition_id = ? AND version_number = ?",
                (edition_id, version_number),
            )
            for m in matches:
                conn.execute(
                    """
                    INSERT INTO doe_norm_matches (
                        edition_id, version_number, classification, norm_type, norm_identifier,
                        start_page, end_page, segmentation_status, matched_terms, matched_action,
                        action_distance, context_snippet, needs_human_review, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        edition_id,
                        version_number,
                        m.get("classification", ""),
                        m.get("norm_type", ""),
                        m.get("norm_identifier", ""),
                        int(m.get("start_page", 0)),
                        int(m.get("end_page", 0)),
                        m.get("segmentation_status", "ok"),
                        m.get("matched_terms", ""),
                        m.get("matched_action", ""),
                        m.get("action_distance"),
                        m.get("context_snippet", ""),
                        int(m.get("needs_human_review", 0)),
                        now,
                    ),
                )

    def list_norm_matches(self, edition_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM doe_norm_matches WHERE edition_id = ? ORDER BY start_page ASC, id ASC",
                (edition_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def summary_counts(self, uf: str) -> dict[str, int]:
        with self._connect() as conn:
            dates_total = conn.execute("SELECT COUNT(*) FROM doe_dates WHERE uf = ?", (uf,)).fetchone()[0]
            eds_cap = conn.execute(
                "SELECT COUNT(*) FROM doe_editions WHERE uf = ? AND status = 'capturado'", (uf,)
            ).fetchone()[0]
            eds_fail = conn.execute(
                "SELECT COUNT(*) FROM doe_editions WHERE uf = ? AND status = 'falha'", (uf,)
            ).fetchone()[0]
            vers_total = conn.execute(
                """
                SELECT COUNT(*) FROM doe_versions v
                JOIN doe_editions e ON e.id = v.edition_id
                WHERE e.uf = ?
                """,
                (uf,),
            ).fetchone()[0]
        return {
            "dates_total": int(dates_total),
            "editions_captured": int(eds_cap),
            "editions_failed": int(eds_fail),
            "versions_total": int(vers_total),
        }
