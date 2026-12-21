import difflib
import re
from datetime import date, datetime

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

# Patterns for numeric dates (DD-MM-YYYY or DD/MM/YYYY) and written dates (DD de mês de YYYY)
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b")
WRITTEN_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})\b",
    re.IGNORECASE,
)

# Legislative note context (MG header updates + Redação dada, Acrescentado, Revogado, etc.)
NORM_NOTE_RE = re.compile(
    r"\((?:[ÚU]LTIMA\s+ATUALIZA[ÇC][ÃA]O|ATUALIZADO\s+AT[ÉE]|Efeitos\s+a\s+partir|Reda[çc][ãa]o|Acrescentad[oa]|Revogad[oa]|Alterad[oa]|Inclu[íi]d[oa]|Vide)[^)]{0,300}\)",
    re.IGNORECASE,
)


def _extract_dates_from_text(text: str) -> list[date]:
    found: list[date] = []

    for d_str, m_str, y_str in NUMERIC_DATE_RE.findall(text):
        try:
            dt = date(int(y_str), int(m_str), int(d_str))
            if 1990 <= dt.year <= 2100:
                found.append(dt)
        except ValueError:
            continue

    for d_str, m_name, y_str in WRITTEN_DATE_RE.findall(text):
        month = MONTHS_PT.get(m_name.lower())
        if not month:
            continue
        try:
            dt = date(int(y_str), month, int(d_str))
            if 1990 <= dt.year <= 2100:
                found.append(dt)
        except ValueError:
            continue

    return found


def compute_diff_summary(old_text: str, new_text: str, max_lines: int = 40) -> tuple[str, list[str]]:
    """
    Compute unified diff between old and new normative text.
    Returns (diff_summary_str, added_or_modified_lines).
    """
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()

    diff_lines = list(
        difflib.unified_diff(old_lines, new_lines, fromfile="anterior", tofile="atual", lineterm="", n=1)
    )
    added_lines = [
        line[1:] for line in diff_lines if line.startswith("+") and not line.startswith("+++")
    ]
    summary = "\n".join(diff_lines[:max_lines])
    if len(diff_lines) > max_lines:
        summary += f"\n... ({len(diff_lines) - max_lines} linhas omitidas)"

    return summary, added_lines


def extract_update_norm_date(old_text: str, new_text: str) -> tuple[str, str]:
    """
    Determine the update date (date of the new norm) in YYYY-MM-DD format.
    Returns (date_iso, source_description).
    """
    _, added_lines = compute_diff_summary(old_text, new_text)
    added_blob = "\n".join(added_lines)

    # 1. Prefer dates inside legislative amendment notes in the added/modified lines
    note_dates: list[date] = []
    for note in NORM_NOTE_RE.findall(added_blob):
        note_dates.extend(_extract_dates_from_text(note))
    if note_dates:
        return max(note_dates).isoformat(), "nota_legislativa_diff"

    # 2. Any date found in the added/modified lines
    diff_dates = _extract_dates_from_text(added_blob)
    if diff_dates:
        return max(diff_dates).isoformat(), "texto_diff"

    # 3. Fallback: most recent legislative note date in the entire new document
    page_note_dates: list[date] = []
    for note in NORM_NOTE_RE.findall(new_text):
        page_note_dates.extend(_extract_dates_from_text(note))
    if page_note_dates:
        return max(page_note_dates).isoformat(), "nota_legislativa_pagina"

    # 4. Final fallback: detection date
    return datetime.now().date().isoformat(), "data_deteccao_fallback"
