from pathlib import Path
from playwright.sync_api import Page

PRINT_CSS = """
@media print {
    header, footer, nav,
    .breadcrumb, .navbar, .menu, .menu-lateral,
    #topo, #rodape, #menu {
        display: none !important;
    }
    main, #conteudo, .conteudo {
        margin: 0 !important;
        padding: 0 !important;
        width: 100% !important;
        max-width: 100% !important;
        float: none !important;
    }
    body {
        background: #ffffff !important;
        color: #000000 !important;
    }
}
"""


def export_current_page_to_pdf(page: Page, output_path: Path) -> None:
    """
    Inject clean print CSS into the loaded Playwright page and export full normative text as PDF.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    page.add_style_tag(content=PRINT_CSS)
    page.emulate_media(media="print")
    page.pdf(
        path=str(output_path),
        format="A4",
        print_background=True,
        margin={"top": "15mm", "right": "12mm", "bottom": "15mm", "left": "12mm"},
    )
    page.emulate_media(media="screen")


def save_pdf_bytes(pdf_bytes: bytes, output_path: Path) -> None:
    """Save downloaded PDF bytes directly to disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(pdf_bytes)
