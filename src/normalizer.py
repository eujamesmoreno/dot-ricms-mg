import hashlib
import io
import re
from bs4 import BeautifulSoup
from pypdf import PdfReader


def extract_normative_text(html: str) -> str:
    """
    Extract and normalize normative text from a SEFAZ-MG HTML page,
    ignoring navigation chrome, headers, footers, and scripts.
    """
    soup = BeautifulSoup(html, "lxml")

    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()

    for selector in [".breadcrumb", ".menu", "#topo", "#rodape", "#menu", ".nav"]:
        for el in soup.select(selector):
            el.decompose()

    target = (
        soup.find("main")
        or soup.find(id="conteudo")
        or soup.find(class_="conteudo")
        or soup.body
        or soup
    )

    lines = []
    for raw_line in target.get_text("\n").splitlines():
        cleaned = re.sub(r"\s+", " ", raw_line).strip()
        if cleaned:
            lines.append(cleaned)

    return "\n".join(lines)


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """
    Extract and normalize text from a PDF document using pypdf.
    """
    reader = PdfReader(io.BytesIO(pdf_bytes))
    lines = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        for raw_line in page_text.splitlines():
            cleaned = re.sub(r"\s+", " ", raw_line).strip()
            if cleaned:
                lines.append(cleaned)
    return "\n".join(lines)


def compute_text_hash(normalized_text: str) -> str:
    """Return SHA-256 hex digest of normalized normative text."""
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()
