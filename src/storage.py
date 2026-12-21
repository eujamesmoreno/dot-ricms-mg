import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class PageRecord:
    url: str
    book_folder: str
    base_filename: str
    title: str
    content_hash: str
    normalized_text: str
    latest_pdf_path: str
    last_norm_date: Optional[str]
    created_at: str
    updated_at: str
    last_checked_at: str


@dataclass
class ExecutionRun:
    id: int
    mode: str
    started_at: str
    finished_at: str
    total_discovered: int
    pending_count: int
    downloaded_count: int
    failed_count: int
    status: str
    report_path: Optional[str]


@dataclass
class FailedDownload:
    url: str
    run_id: int
    mode: str
    title: str
    error_reason: str
    failed_at: str


class StateStorage:
    """SQLite persistence for monitored RICMS-MG pages and change history."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pages (
                    url TEXT PRIMARY KEY,
                    book_folder TEXT NOT NULL,
                    base_filename TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    normalized_text TEXT NOT NULL,
                    latest_pdf_path TEXT NOT NULL,
                    last_norm_date TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS change_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    detected_at TEXT NOT NULL,
                    norm_date TEXT NOT NULL,
                    old_hash TEXT NOT NULL,
                    new_hash TEXT NOT NULL,
                    pdf_path TEXT NOT NULL,
                    diff_summary TEXT NOT NULL,
                    FOREIGN KEY (url) REFERENCES pages(url)
                );

                CREATE TABLE IF NOT EXISTS execution_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    total_discovered INTEGER NOT NULL,
                    pending_count INTEGER NOT NULL,
                    downloaded_count INTEGER NOT NULL,
                    failed_count INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    report_path TEXT
                );

                CREATE TABLE IF NOT EXISTS failed_downloads (
                    url TEXT PRIMARY KEY,
                    run_id INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    title TEXT NOT NULL,
                    error_reason TEXT NOT NULL,
                    failed_at TEXT NOT NULL
                );
                """
            )

    def get_page(self, url: str) -> Optional[PageRecord]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM pages WHERE url = ?", (url,)).fetchone()
            if not row:
                return None
            return PageRecord(**dict(row))

    def list_all_pages(self) -> list[PageRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM pages ORDER BY book_folder, base_filename").fetchall()
            return [PageRecord(**dict(r)) for r in rows]

    def upsert_page(
        self,
        url: str,
        book_folder: str,
        base_filename: str,
        title: str,
        content_hash: str,
        normalized_text: str,
        latest_pdf_path: str,
        last_norm_date: Optional[str],
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            existing = conn.execute("SELECT created_at FROM pages WHERE url = ?", (url,)).fetchone()
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO pages (
                    url, book_folder, base_filename, title, content_hash,
                    normalized_text, latest_pdf_path, last_norm_date,
                    created_at, updated_at, last_checked_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    book_folder = excluded.book_folder,
                    base_filename = excluded.base_filename,
                    title = excluded.title,
                    content_hash = excluded.content_hash,
                    normalized_text = excluded.normalized_text,
                    latest_pdf_path = excluded.latest_pdf_path,
                    last_norm_date = excluded.last_norm_date,
                    updated_at = excluded.updated_at,
                    last_checked_at = excluded.last_checked_at
                """,
                (
                    url,
                    book_folder,
                    base_filename,
                    title,
                    content_hash,
                    normalized_text,
                    latest_pdf_path,
                    last_norm_date,
                    created_at,
                    now,
                    now,
                ),
            )

    def touch_checked(self, url: str) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute("UPDATE pages SET last_checked_at = ? WHERE url = ?", (now, url))

    def record_change(
        self,
        url: str,
        norm_date: str,
        old_hash: str,
        new_hash: str,
        pdf_path: str,
        diff_summary: str,
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO change_history (
                    url, detected_at, norm_date, old_hash, new_hash, pdf_path, diff_summary
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (url, now, norm_date, old_hash, new_hash, pdf_path, diff_summary),
            )

    def create_run(
        self,
        mode: str,
        started_at: str,
        total_discovered: int = 0,
        pending_count: int = 0,
        downloaded_count: int = 0,
        failed_count: int = 0,
        status: str = "running",
        report_path: Optional[str] = None,
    ) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO execution_runs (
                    mode, started_at, finished_at, total_discovered,
                    pending_count, downloaded_count, failed_count, status, report_path
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mode,
                    started_at,
                    now,
                    total_discovered,
                    pending_count,
                    downloaded_count,
                    failed_count,
                    status,
                    report_path,
                ),
            )
            return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        total_discovered: int,
        pending_count: int,
        downloaded_count: int,
        failed_count: int,
        status: str,
        report_path: Optional[str] = None,
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE execution_runs
                SET finished_at = ?,
                    total_discovered = ?,
                    pending_count = ?,
                    downloaded_count = ?,
                    failed_count = ?,
                    status = ?,
                    report_path = ?
                WHERE id = ?
                """,
                (
                    now,
                    total_discovered,
                    pending_count,
                    downloaded_count,
                    failed_count,
                    status,
                    report_path,
                    run_id,
                ),
            )

    def get_last_run(self, mode: Optional[str] = None) -> Optional[ExecutionRun]:
        with self._connect() as conn:
            if mode:
                row = conn.execute(
                    "SELECT * FROM execution_runs WHERE mode = ? ORDER BY id DESC LIMIT 1",
                    (mode,),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM execution_runs ORDER BY id DESC LIMIT 1").fetchone()
            return ExecutionRun(**dict(row)) if row else None

    def list_recent_runs(self, limit: int = 15) -> list[ExecutionRun]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM execution_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [ExecutionRun(**dict(r)) for r in rows]

    def record_failure(self, url: str, run_id: int, mode: str, title: str, error_reason: str) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO failed_downloads (url, run_id, mode, title, error_reason, failed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    run_id = excluded.run_id,
                    mode = excluded.mode,
                    title = excluded.title,
                    error_reason = excluded.error_reason,
                    failed_at = excluded.failed_at
                """,
                (url, run_id, mode, title, error_reason, now),
            )

    def clear_failure(self, url: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM failed_downloads WHERE url = ?", (url,))

    def list_failures(self) -> list[FailedDownload]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM failed_downloads ORDER BY failed_at DESC").fetchall()
            return [FailedDownload(**dict(r)) for r in rows]
