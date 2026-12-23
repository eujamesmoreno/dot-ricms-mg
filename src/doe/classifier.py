import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from src.doe.segmenter import SegmentedNorm

CLASSIFIER_VERSION = "mg.1.0"
MAX_ACTION_DISTANCE = 300

LIGATURE_MAP = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
OTHER_UFS = r"AC|AL|AM|AP|BA|CE|DF|ES|GO|MA|MS|MT|PA|PB|PE|PI|PR|RJ|RN|RO|RR|RS|SC|SE|SP|TO"
ALL_UFS = rf"MG|{OTHER_UFS}"
INDEXER_LABELS = {"UFEMG", "Unidade Fiscal do Estado de Minas Gerais"}

TARGET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("RICMS-MG", re.compile(r"\bricms\s*[-/–—]?\s*mg\b", re.IGNORECASE)),
    ("RICMS", re.compile(rf"\bricms\b(?!\s*(?:[-/–—]|\s)\s*(?:{ALL_UFS})\b)", re.IGNORECASE)),
    (
        "Regulamento do ICMS",
        re.compile(
            r"\bregulamento\s+do\s+(?:icms|imposto\s+sobre\s+(?:opera(?:ç|c)[õo]es\s+relativas\s+[àa]\s+)?circula(?:ç|c)[ãa]o\s+de\s+mercadorias)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Decreto 48.589/2023",
        re.compile(r"\bdecretos?\s+(?:estadual\s+)?(?:n[º°o\.]*s?\.?\s*)?48\.?589(?:\s*/\s*(?:20)?23)?\b", re.IGNORECASE),
    ),
    (
        "Decreto 43.080/2002",
        re.compile(r"\bdecretos?\s+(?:estadual\s+)?(?:n[º°o\.]*s?\.?\s*)?43\.?080(?:\s*/\s*(?:20)?02)?\b", re.IGNORECASE),
    ),
    ("UFEMG", re.compile(r"\bufemg\b", re.IGNORECASE)),
    (
        "Unidade Fiscal do Estado de Minas Gerais",
        re.compile(r"\bunidade\s+fiscal\s+do\s+estado\s+de\s+minas\s+gerais\b", re.IGNORECASE),
    ),
]

GENERAL_ACTION_RE = re.compile(
    r"\b(?:"
    r"passa(?:m)?\s+a\s+vigorar\s+(?:com\s+a\s+seguinte\s+reda(?:ç|c)[ãa]o|acresc(?:id[oa]s?|entad[oa]s?))"
    r"|d[áa]\s+nova\s+reda(?:ç|c)[ãa]o"
    r"|fica(?:m)?\s+(?:alterad[oa]s?|acrescid[oa]s?|acrescentad[oa]s?|revogad[oa]s?|prorrogad[oa]s?|fixad[oa]s?|atualizad[oa]s?|divulgad[oa]s?|estabelecid[oa]s?\s+os?\s+valor(?:es)?)"
    r"|altera(?:m|r)?|acrescenta(?:m|r)?|acresce(?:m|r)?|revoga(?:m|r)?(?!\s*-?\s*se\s+as\s+(?:demais\s+)?disposi(?:ç|c)[õo]es\s+em\s+contr[áa]rio)"
    r"|prorroga(?:m|r)?|fixa(?:m|r)?|atualiza(?:m|r)?|divulga(?:m|r)?|modifica(?:m|r)?|suprime(?:m|r)?|inclui(?:r|em)?|exclui(?:r|em)?|substitui(?:r|em)?|insere(?:m|r)?|suspende(?:m|r)?"
    r")\b",
    re.IGNORECASE,
)

INDEXER_ACTION_RE = re.compile(
    r"\b(?:fica(?:m)?\s+(?:fixad[oa]s?|atualizad[oa]s?|divulgad[oa]s?)|fixa(?:m|r)?|atualiza(?:m|r)?|divulga(?:m|r)?|estabelece(?:m|r)?\s+os?\s+valor(?:es)?)\b",
    re.IGNORECASE,
)

NEGATION_RE = re.compile(r"(?:^|\s)(?:n[ãa]o|sem)\s+(?:se\s+)?$", re.IGNORECASE)
CPF_DOTTED_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
CPF_RAW_RE = re.compile(r"\b(CPF\s*(?:n[º°o\.]*)?\s*[:\-]?\s*)\d{11}\b", re.IGNORECASE)


@dataclass
class ClassifiedNorm:
    classification: str
    norm_type: str
    norm_identifier: str
    start_page: int
    end_page: int
    segmentation_status: str
    matched_terms: list[str]
    context_snippet: str
    needs_human_review: int
    matched_action: str = ""
    action_distance: Optional[int] = None


def normalize_for_classification(text: str) -> str:
    if not text:
        return ""
    out = text
    for lig, rep in LIGATURE_MAP.items():
        out = out.replace(lig, rep)
    out = unicodedata.normalize("NFKC", out)
    out = re.sub(r"[\-\u00ad]\s*\n\s*", "", out)
    out = out.replace("\u00ad", "")
    return re.sub(r"\s+", " ", out).strip()


def mask_cpf(text: str) -> str:
    return CPF_RAW_RE.sub(r"\1***********", CPF_DOTTED_RE.sub("***.***.***-**", text))


def _span_distance(a_s: int, a_e: int, b_s: int, b_e: int) -> int:
    if a_e < b_s:
        return b_s - a_e
    if b_e < a_s:
        return a_s - b_e
    return 0


def _extract_snippet(text: str, span: Optional[tuple[int, int]], radius: int = 120) -> str:
    if not span:
        return mask_cpf(text[:240])
    s, e = max(0, span[0] - radius), min(len(text), span[1] + radius)
    snip = text[s:e].strip()
    return mask_cpf(("..." if s > 0 else "") + snip + ("..." if e < len(text) else ""))


def classify_norm(norm: SegmentedNorm) -> ClassifiedNorm:
    text = normalize_for_classification(norm.text)
    ident = f"{norm.norm_type} {norm.norm_number}".strip() or norm.norm_type
    matched_terms: list[str] = []
    target_hits: list[tuple[str, int, int]] = []
    for label, pat in TARGET_PATTERNS:
        for m in pat.finditer(text):
            target_hits.append((label, m.start(), m.end()))
            if label not in matched_terms:
                matched_terms.append(label)

    if not target_hits:
        return ClassifiedNorm(
            "nao_relevante",
            norm.norm_type,
            ident,
            norm.start_page,
            norm.end_page,
            norm.segmentation_status,
            [],
            "",
            0,
        )

    if "RICMS-MG" in matched_terms and "RICMS" in matched_terms:
        matched_terms.remove("RICMS")

    best_dist: Optional[int] = None
    best_action = ""
    best_span = (target_hits[0][1], target_hits[0][2])
    for label, ts, te in target_hits:
        pat = INDEXER_ACTION_RE if label in INDEXER_LABELS else GENERAL_ACTION_RE
        for am in pat.finditer(text):
            if NEGATION_RE.search(text[max(0, am.start() - 15) : am.start()]):
                continue
            d = _span_distance(am.start(), am.end(), ts, te)
            if d <= MAX_ACTION_DISTANCE and (best_dist is None or d < best_dist):
                best_dist, best_action = d, am.group(0)
                best_span = (min(am.start(), ts), max(am.end(), te))

    is_direct = best_dist is not None and norm.segmentation_status == "ok"
    return ClassifiedNorm(
        classification="relevante_direta" if is_direct else "relevante_indireta_ou_duvidosa",
        norm_type=norm.norm_type,
        norm_identifier=ident,
        start_page=norm.start_page,
        end_page=norm.end_page,
        segmentation_status=norm.segmentation_status,
        matched_terms=matched_terms,
        context_snippet=_extract_snippet(text, best_span),
        needs_human_review=0 if is_direct else 1,
        matched_action=best_action,
        action_distance=best_dist,
    )


def classify_blocks(norms: list[SegmentedNorm]) -> list[ClassifiedNorm]:
    return [classify_norm(n) for n in norms]
