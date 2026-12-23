import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

import fitz

SEGMENTER_VERSION = "4b.3"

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
    r"(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})",
    re.IGNORECASE,
)
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")

NORM_HEADER_RE = re.compile(
    r"^(DECRETO(?:\s+LEGISLATIVO)?|LEI(?:\s+COMPLEMENTAR|\s+ORDIN[ÁA]RIA)?|PORTARIA(?:\s+CONJUNTA)?|"
    r"INSTRU[ÇC][ÃA]O\s+NORMATIVA|RESOLU[ÇC][ÃA]O|ATO(?:\s+DECLARAT[ÓO]RIO|\s+NORMATIVO)?|"
    r"MEDIDA\s+PROVIS[ÓO]RIA|EMENDA\s+CONSTITUCIONAL)\s+"
    r"(?:N[º°o\.]*\s*)?([0-9][0-9./-]*)(.*)$",
    re.IGNORECASE,
)

ADMIN_BOUNDARY_RE = re.compile(
    r"^(TERMO\s+ADITIVO\s+(?:A|AO|DE|DO|N[º°o])\b|EXTRATO\s+DE\b|EDITAL\s+DE\b|AVISO\s+DE\b|RESUMO\s+DE\b|"
    r"CONTRATO\s+N[º°o]\s*\d|DI[ÁA]RIA\s*$|LICEN[ÇC]A\s+PR[ÊE]MIO\s*$|\d+[º°]\s+TAC\s+N[º°])",
    re.IGNORECASE,
)

# Continuação de título quebrado em duas linhas: "DE <dia> DE <mês> DE <ano>"
BROKEN_DATE_NEXT_LINE_RE = re.compile(
    r"^\s*DE\s+\d{1,2}\s+DE\s+(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+DE\s+\d{4}\b",
    re.IGNORECASE,
)

# Detecta palavras com letras espaçadas, ex.: "D E C R E T O" ou "P O R T A R I A"
SPACED_WORD_RE = re.compile(r"\b(?:[A-ZÀ-Ú]\s+){2,}[A-ZÀ-Ú]\b")

# Continuação de frase na linha anterior (termina com pontuação não-terminal, preposição/artigo/conjunção ou abreviação)
PREV_CONTINUATION_TAIL_RE = re.compile(
    r"(?:[,;:\-–(/]|\b(?:a|o|as|os|e|ou|de|do|da|dos|das|no|na|nos|nas|em|por|pelo|pela|pelos|pelas|"
    r"com|para|ao|à|às|aos|que|conforme|segundo|mediante|sob|sobre|entre|art\.|arts\.|inc\.|n\.?º|nº\.?))$",
    re.IGNORECASE,
)

# Padrões de citação ou continuação de frase no restante da linha após o número da norma
CITATION_REST_RE = re.compile(
    r"(?:;\s*$|;"
    r"|,\s*(?:e\s+(?:altera[çc][õo]es|posteriores|respectivas)|e\s*$|disciplina\b|disp[õo]e\b|"
    r"institui\b|altera\b|revoga\b|aprova\b|regulamenta\b|que\s+|combinado\b|com\s+fundamento\b|"
    r"nos\s+termos\b|aprovad[oa]\b|alterad[oa]\b|decreto\b|lei\b|portaria\b)"
    r"|\.\s*(?:Decreto|Lei|Portaria)\b"
    r"|\be\s+(?:altera[çc][õo]es|posteriores\s+altera[çc][õo]es)\b)",
    re.IGNORECASE,
)


@dataclass
class SegmentedNorm:
    norm_type: str
    norm_number: str
    norm_date: str
    start_page: int
    end_page: int
    text: str
    segmentation_status: str  # "ok" | "falha_secao_inteira"


@dataclass
class SegmentationResult:
    pdf_path: str
    total_pages: int
    publication_pages: list[int]
    skipped_front_pages: list[int]
    norms: list[SegmentedNorm]
    uncovered_publication_pages: list[int]


def _collapse_spaced_letters(line: str) -> str:
    """Convert spaced uppercase headers like 'D E C R E T O' into 'DECRETO'."""
    return SPACED_WORD_RE.sub(lambda m: m.group(0).replace(" ", ""), line)


def _normalize_type(raw_type: str) -> str:
    nfkd = unicodedata.normalize("NFKD", raw_type.upper())
    ascii_t = nfkd.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", "_", ascii_t.strip())


def _extract_norm_date(text: str) -> str:
    m_w = WRITTEN_DATE_RE.search(text)
    if m_w:
        month = MONTHS_PT.get(m_w.group(2).lower())
        if month:
            try:
                return date(int(m_w.group(3)), month, int(m_w.group(1))).isoformat()
            except ValueError:
                pass
    m_n = NUMERIC_DATE_RE.search(text)
    if m_n:
        try:
            return date(int(m_n.group(3)), int(m_n.group(2)), int(m_n.group(1))).isoformat()
        except ValueError:
            pass
    return ""


def _is_front_matter_page(page_num: int, page_text: str) -> bool:
    """Identify cover/summary (page 1) and authorities directory (pages 2-3)."""
    if page_num > 4:
        return False
    upper = page_text.upper()
    if page_num == 1 and ("NESTA EDIÇÃO" in upper or "NESTA EDICAO" in upper or "ANO CXXX" in upper):
        return True
    # Páginas com seção normativa ou verbos de promulgação não são front-matter
    if any(
        marker in upper
        for marker in (
            "DECRETA:",
            "RESOLVE:",
            "DECRETO Nº",
            "DECRETO N°",
            "LEI Nº",
            "LEI N°",
            "PORTARIA Nº",
            "PORTARIA N°",
        )
    ):
        return False
    if re.search(r"^\s*ADMINISTRA(?:Ç|C)[ÃA]O\s+DIRETA\s+E\s+INDIRETA\s*$", upper, re.MULTILINE):
        return True
    if page_num <= 3 and "GOVERNO DO ESTADO DO PARÁ" in upper and "GOVERNADOR" in upper:
        return True
    return False


def _extract_page_lines_in_reading_order(page: fitz.Page) -> list[str]:
    """Extract text lines preserving multi-column (2-column) reading order."""
    width = page.rect.width
    height = page.rect.height
    mid_x = width / 2.0

    blocks = []
    for b in page.get_text("blocks"):
        if len(b) < 7 or b[6] != 0:
            continue
        x0, y0, x1, y1, txt = float(b[0]), float(b[1]), float(b[2]), float(b[3]), b[4]
        stripped = txt.strip()
        if not stripped:
            continue
        # Ignora cabeçalho de página ("DIÁRIO OFICIAL Nº ...") e rodapé de assinatura digital
        if y0 < 34.0 and ("DIÁRIO OFICIAL" in stripped.upper() or "DIARIO OFICIAL" in stripped.upper()):
            continue
        if y0 > height - 45.0 and "assinado digitalmente" in stripped.lower():
            continue
        blocks.append((x0, y0, x1, y1, stripped))

    # Separa blocos que atravessam as duas colunas no topo vs coluna esquerda vs coluna direita
    top_wide = []
    left_col = []
    right_col = []
    for x0, y0, x1, y1, txt in blocks:
        if x0 < mid_x - 15 and x1 > mid_x + 60 and y0 < 120:
            top_wide.append((y0, x0, txt))
        elif x0 < mid_x - 10:
            left_col.append((y0, x0, txt))
        else:
            right_col.append((y0, x0, txt))

    ordered = sorted(top_wide) + sorted(left_col) + sorted(right_col)
    lines: list[str] = []
    for _, _, txt in ordered:
        for raw_line in txt.splitlines():
            cleaned = re.sub(r"\s+", " ", raw_line).strip()
            if cleaned:
                lines.append(cleaned)
    return lines


def _is_real_norm_title(
    prev_lines: list[str],
    collapsed: str,
    rest: str,
    next_line: Optional[str] = None,
) -> bool:
    """Distinguish a real norm title from an inline legal citation or sentence continuation."""
    if prev_lines:
        prev = prev_lines[-1].strip()
        if PREV_CONTINUATION_TAIL_RE.search(prev):
            return False
    if CITATION_REST_RE.search(rest):
        return False
    stripped = collapsed.rstrip()
    if stripped.endswith(";"):
        return False
    if stripped.endswith(","):
        if next_line and BROKEN_DATE_NEXT_LINE_RE.match(next_line):
            return True
        return False
    return True


def segment_pdf(pdf_path: Path) -> SegmentationResult:
    """Read a captured DOE-PA PDF and segment its publication pages into individual blocks."""
    doc = fitz.open(pdf_path)
    try:
        total_pages = len(doc)
        skipped_front_pages: list[int] = []
        publication_pages: list[int] = []
        page_lines: list[tuple[int, str]] = []

        for idx in range(total_pages):
            pnum = idx + 1
            page = doc[idx]
            lines = _extract_page_lines_in_reading_order(page)
            joined = "\n".join(lines)
            if _is_front_matter_page(pnum, joined):
                skipped_front_pages.append(pnum)
                continue
            publication_pages.append(pnum)
            for ln in lines:
                page_lines.append((pnum, ln))
    finally:
        doc.close()

    blocks: list[dict] = []
    current: Optional[dict] = None

    def _flush_current() -> None:
        nonlocal current
        if current is not None:
            text = "\n".join(current["lines"]).strip()
            if text:
                blocks.append(
                    {
                        "norm_type": current["norm_type"],
                        "norm_number": current["norm_number"],
                        "norm_date": current["norm_date"],
                        "start_page": current["start_page"],
                        "end_page": current["end_page"],
                        "text": text,
                        "segmentation_status": current["segmentation_status"],
                    }
                )
            current = None

    for idx_line, (pnum, raw_line) in enumerate(page_lines):
        collapsed = _collapse_spaced_letters(raw_line)
        next_collapsed = (
            _collapse_spaced_letters(page_lines[idx_line + 1][1])
            if idx_line + 1 < len(page_lines)
            else None
        )

        # Ignora referências de anexo ("ANEXO A PORTARIA Nº ...") como início de nova norma
        is_annex_ref = bool(re.match(r"^ANEXO\b", collapsed, re.IGNORECASE))
        m_norm = None if is_annex_ref else NORM_HEADER_RE.match(collapsed)

        if m_norm:
            raw_type, raw_num, rest = m_norm.group(1), m_norm.group(2), m_norm.group(3)
            prev_lines = current["lines"] if current is not None else []
            if _is_real_norm_title(prev_lines, collapsed, rest, next_line=next_collapsed):
                _flush_current()
                norm_date = _extract_norm_date(rest)
                current = {
                    "norm_type": _normalize_type(raw_type),
                    "norm_number": raw_num.strip(".,- "),
                    "norm_date": norm_date,
                    "start_page": pnum,
                    "end_page": pnum,
                    "lines": [collapsed],
                    "segmentation_status": "ok",
                }
                continue

        if ADMIN_BOUNDARY_RE.match(collapsed):
            _flush_current()
            current = {
                "norm_type": "ATO_ADMINISTRATIVO",
                "norm_number": "",
                "norm_date": _extract_norm_date(collapsed),
                "start_page": pnum,
                "end_page": pnum,
                "lines": [collapsed],
                "segmentation_status": "ok",
            }
            continue

        if current is None:
            # Texto em página de publicação antes de qualquer cabeçalho reconhecido -> fallback
            current = {
                "norm_type": "DESCONHECIDO",
                "norm_number": "",
                "norm_date": "",
                "start_page": pnum,
                "end_page": pnum,
                "lines": [collapsed],
                "segmentation_status": "falha_secao_inteira",
            }
        else:
            current["lines"].append(collapsed)
            current["end_page"] = max(current["end_page"], pnum)
            if not current["norm_date"] and len(current["lines"]) <= 5:
                current["norm_date"] = _extract_norm_date(collapsed)

    _flush_current()

    # Garante cobertura de 100% das páginas de publicação
    covered_pages: set[int] = set()
    for b in blocks:
        for p in range(b["start_page"], b["end_page"] + 1):
            covered_pages.add(p)

    uncovered = sorted(set(publication_pages) - covered_pages)
    for p in uncovered:
        blocks.append(
            {
                "norm_type": "DESCONHECIDO",
                "norm_number": "",
                "norm_date": "",
                "start_page": p,
                "end_page": p,
                "text": "",
                "segmentation_status": "falha_secao_inteira",
            }
        )

    blocks.sort(key=lambda b: (b["start_page"], b["end_page"]))
    norms = [SegmentedNorm(**b) for b in blocks]

    return SegmentationResult(
        pdf_path=str(pdf_path),
        total_pages=total_pages,
        publication_pages=publication_pages,
        skipped_front_pages=skipped_front_pages,
        norms=norms,
        uncovered_publication_pages=uncovered,
    )
