import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

import fitz

MONTHS_PT = {
    "janeiro": 1,
    "fevereiro": 2,
    "março": 3,
    "marco": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}

WRITTEN_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})\b",
    re.IGNORECASE,
)
EDITION_NUMBER_RE = re.compile(r"n[º°o\.]\s*([\d.]+)", re.IGNORECASE)
PUA_CONTROL_RE = re.compile(r"[\uf000-\uf8ff\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class PdfInspection:
    file_sha256: str
    text_sha256: str
    page_count: int
    text_chars: int
    is_scanned: bool
    page1_date: Optional[str]
    edition_number: str


def clean_pdf_text(raw: str) -> str:
    cleaned = PUA_CONTROL_RE.sub(" ", raw or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_page1_date(page1_text: str) -> Optional[str]:
    norm = clean_pdf_text(page1_text)
    for d_str, m_name, y_str in WRITTEN_DATE_RE.findall(norm):
        month = MONTHS_PT.get(m_name.lower())
        if not month:
            continue
        try:
            return date(int(y_str), month, int(d_str)).isoformat()
        except ValueError:
            continue
    return None


def extract_edition_number(page1_text: str) -> str:
    norm = clean_pdf_text(page1_text)
    m = EDITION_NUMBER_RE.search(norm)
    return m.group(1).strip(".") if m else ""


def inspect_pdf_bytes(pdf_bytes: bytes) -> PdfInspection:
    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Conteúdo não possui assinatura %PDF válida.")

    file_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page_count = len(doc)
        if page_count == 0:
            raise ValueError("PDF sem páginas.")

        page1_text = doc[0].get_text("text")
        page1_date = extract_page1_date(page1_text)
        edition_number = extract_edition_number(page1_text)

        norm_lines: list[str] = []
        total_chars = 0
        for page in doc:
            raw = page.get_text("text")
            total_chars += len(raw.strip())
            for line in raw.splitlines():
                cleaned = clean_pdf_text(line)
                if cleaned:
                    norm_lines.append(cleaned)

        text_sha256 = hashlib.sha256("\n".join(norm_lines).encode("utf-8")).hexdigest()
        avg_chars = total_chars / max(page_count, 1)
        is_scanned = total_chars == 0 or avg_chars < 50.0

        return PdfInspection(
            file_sha256=file_sha256,
            text_sha256=text_sha256,
            page_count=page_count,
            text_chars=total_chars,
            is_scanned=is_scanned,
            page1_date=page1_date,
            edition_number=edition_number,
        )
    finally:
        doc.close()
