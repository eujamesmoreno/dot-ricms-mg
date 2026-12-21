import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urljoin, urldefrag

from bs4 import BeautifulSoup

from config import BASE_URL, INDEX_URL

IGNORE_FILENAMES = {
    "ajuda.html",
    "mapa.html",
    "acessibilidade.html",
    "index.html",
    "ricms1996_opcao.html",
    "ricms1991_opcao.html",
}

IGNORE_PREFIXES = (
    f"{BASE_URL}/export/utilidades/",
    f"{BASE_URL}/empresas/legislacao_tributaria/ricms/duvidas_frequentes/",
)


@dataclass
class IndexEntry:
    url: str
    book_folder: str
    base_filename: str
    title: str
    is_pdf: bool = False


@dataclass
class SummaryTarget:
    url: str
    book_folder: str
    pdf_only: bool
    is_option_page: bool = False


def _slugify(text: str, max_len: int = 75) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")
    return cleaned[:max_len].strip("_") or "documento"


def _classify_summary_url(url: str) -> tuple[str, bool, bool]:
    """
    Classify a SEFAZ-MG summary or option URL into:
    (book_folder, pdf_only, is_option_page).
    """
    lower = url.lower()
    if "ricms1996_opcao" in lower:
        return "RICMS_1996", False, True
    if "ricms1991_opcao" in lower:
        return "RICMS_1991", False, True
    if "ricms2023/sumario2023" in lower:
        return "RICMS_2023/COM_Revogados_PDF", True, False
    if "ricms_2023_seco/sumario2023seco" in lower:
        return "RICMS_2023/SEM_Revogados_PDF", True, False
    if "ricms_2023_seco/sumario2023_1" in lower:
        return "RICMS_2023/SEM_Revogados_HTML", False, False
    if "ricms/sumario2002" in lower:
        return "RICMS_2002/COM_Revogados_PDF", True, False
    if "ricms_2002_seco/sumario2002seco" in lower:
        return "RICMS_2002/SEM_Revogados_PDF", True, False
    if "ricms_2002_seco/sumario2002" in lower:
        return "RICMS_2002/SEM_Revogados_HTML", False, False
    if "ricms_1996_seco/sumario" in lower:
        return "RICMS_1996/SEM_Revogados_HTML", False, False
    if "ricms/sumario.html" in lower:
        return "RICMS_1996/COM_Revogados_HTML", False, False
    if "ricms_1991_seco/ricms91_sumario" in lower:
        return "RICMS_1991/SEM_Revogados_HTML", False, False
    if "ricms/ricms91_sumario" in lower:
        return "RICMS_1991/COM_Revogados_HTML", False, False

    # Generic fallback for any new version/summary page added in the future
    slug = _slugify(lower.rsplit("/", 1)[-1].rsplit(".", 1)[0], max_len=40)
    return f"Outros/{slug}", False, False


def _priority_key(target: SummaryTarget) -> tuple[int, str]:
    """
    Ensure 'Texto COM os dispositivos revogados: Versão em PDF' (2023, then 2002)
    is always processed first.
    """
    folder = target.book_folder
    if folder == "RICMS_2023/COM_Revogados_PDF":
        return (0, folder)
    if folder == "RICMS_2023/SEM_Revogados_PDF":
        return (1, folder)
    if folder == "RICMS_2023/SEM_Revogados_HTML":
        return (2, folder)
    if folder == "RICMS_2002/COM_Revogados_PDF":
        return (3, folder)
    if folder == "RICMS_2002/SEM_Revogados_PDF":
        return (4, folder)
    if folder == "RICMS_2002/SEM_Revogados_HTML":
        return (5, folder)
    if folder.startswith("RICMS_1996"):
        return (6, folder)
    if folder.startswith("RICMS_1991"):
        return (7, folder)
    return (8, folder)


def parse_ricms_main_index(html: str) -> list[SummaryTarget]:
    """
    Parse the SEFAZ-MG RICMS main page and return ordered SummaryTarget items.
    Prioritizes 'Texto COM os dispositivos revogados: Versão em PDF' (2023).
    """
    soup = BeautifulSoup(html, "lxml")
    discovered: dict[str, SummaryTarget] = {}

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("mailto:", "javascript:", "#")):
            continue
        full_url, _ = urldefrag(urljoin(INDEX_URL, href))
        if not full_url.startswith(BASE_URL):
            continue
        if "/empresas/legislacao_tributaria/ricms" not in full_url.lower():
            continue
        if full_url.rstrip("/") == INDEX_URL.rstrip("/"):
            continue
        if any(full_url.startswith(p) for p in IGNORE_PREFIXES):
            continue
        if not full_url.lower().endswith((".html", ".htm")):
            continue

        book_folder, pdf_only, is_option_page = _classify_summary_url(full_url)
        if full_url not in discovered:
            discovered[full_url] = SummaryTarget(
                url=full_url,
                book_folder=book_folder,
                pdf_only=pdf_only,
                is_option_page=is_option_page,
            )

    targets = list(discovered.values())
    targets.sort(key=_priority_key)
    return targets


def parse_option_page(html: str, option_url: str) -> list[SummaryTarget]:
    """
    Parse option pages (e.g. ricms1996_opcao.html, ricms1991_opcao.html)
    to extract their COM/SEM revogados summary pages.
    """
    soup = BeautifulSoup(html, "lxml")
    targets: dict[str, SummaryTarget] = {}

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("mailto:", "javascript:", "#")):
            continue
        full_url, _ = urldefrag(urljoin(option_url, href))
        if not full_url.startswith(BASE_URL):
            continue
        if "/empresas/legislacao_tributaria/ricms" not in full_url.lower():
            continue
        if any(full_url.startswith(p) for p in IGNORE_PREFIXES):
            continue
        fname = full_url.rsplit("/", 1)[-1].lower()
        if fname in IGNORE_FILENAMES:
            continue
        if "sumario" not in fname:
            continue

        book_folder, pdf_only, _ = _classify_summary_url(full_url)
        targets[full_url] = SummaryTarget(
            url=full_url,
            book_folder=book_folder,
            pdf_only=pdf_only,
            is_option_page=False,
        )

    result = list(targets.values())
    result.sort(key=_priority_key)
    return result


def parse_summary_page(
    html: str,
    summary_url: str,
    book_folder: str,
    pdf_only: bool = False,
) -> list[IndexEntry]:
    """
    Parse a SEFAZ-MG summary page and return deduplicated IndexEntry items.
    """
    soup = BeautifulSoup(html, "lxml")
    entries: dict[str, IndexEntry] = {}

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("mailto:", "javascript:", "#")):
            continue
        full_url, _ = urldefrag(urljoin(summary_url, href))
        if not full_url.startswith(BASE_URL):
            continue
        if full_url.endswith("/") or full_url.rstrip("/") == summary_url.rstrip("/"):
            continue
        if any(full_url.startswith(p) for p in IGNORE_PREFIXES):
            continue
        if "/empresas/legislacao_tributaria/ricms" not in full_url.lower():
            continue
        if "/decretos/" in full_url.lower():
            continue

        fname = full_url.rsplit("/", 1)[-1]
        fname_lower = fname.lower()
        if fname_lower in IGNORE_FILENAMES:
            continue

        is_pdf = fname_lower.endswith(".pdf")
        if pdf_only and not is_pdf:
            continue
        if not pdf_only and not fname_lower.endswith((".pdf", ".html", ".htm")):
            continue

        if full_url in entries:
            continue

        link_text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        stem = fname.rsplit(".", 1)[0]
        if is_pdf:
            base_filename = _slugify(stem, max_len=80)
            title = f"{link_text} ({fname})" if link_text and link_text.upper() != "PDF" else fname
        else:
            desc_slug = _slugify(link_text if len(link_text) > 3 else stem, max_len=55)
            base_filename = f"{_slugify(stem, max_len=35)}_{desc_slug}"
            title = link_text or stem

        entries[full_url] = IndexEntry(
            url=full_url,
            book_folder=book_folder,
            base_filename=base_filename,
            title=title,
            is_pdf=is_pdf,
        )

    return list(entries.values())
