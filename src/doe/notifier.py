import csv
from datetime import datetime
from pathlib import Path

from src.doe.classifier import mask_cpf
from src.doe.storage import DoeStorage


def generate_local_doe_report(
    storage: DoeStorage,
    uf: str,
    log_dir: Path,
    dry_run: bool = True,
) -> tuple[Path, Path]:
    """Generate local markdown progress report and CSV of classified matches (no email sent)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    counts = storage.summary_counts(uf)
    editions = storage.list_editions_by_status(uf, ("capturado",))

    csv_path = log_dir / "doe_notificacoes_dry_run.csv"
    rows: list[dict] = []
    for ed in editions:
        for m in storage.list_norm_matches(ed.id):
            rows.append(
                {
                    "pub_date": ed.pub_date,
                    "edition_type": ed.edition_type,
                    "edition_number": ed.edition_number,
                    "classification": m["classification"],
                    "norm_type": m["norm_type"],
                    "norm_identifier": m["norm_identifier"],
                    "pages": f"{m['start_page']}-{m['end_page']}",
                    "matched_terms": m["matched_terms"],
                    "needs_human_review": m["needs_human_review"],
                    "mode": "dry_run" if dry_run else "live",
                    "snippet": mask_cpf(m["context_snippet"])[:240],
                }
            )

    fieldnames = [
        "pub_date",
        "edition_type",
        "edition_number",
        "classification",
        "norm_type",
        "norm_identifier",
        "pages",
        "matched_terms",
        "needs_human_review",
        "mode",
        "snippet",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    md_path = log_dir / "doe_relatorio_progresso.md"
    ts = datetime.now().isoformat(timespec="seconds")
    md_lines = [
        f"# Relatório de Progresso DOE-{uf.upper()}",
        "",
        f"- **Atualizado em:** {ts}",
        f"- **Modo de notificação:** {'dry-run (local, sem e-mail)' if dry_run else 'live'}",
        f"- **Datas registradas:** {counts['dates_total']}",
        f"- **Edições capturadas:** {counts['editions_captured']}",
        f"- **Edições com falha:** {counts['editions_failed']}",
        f"- **Versões registradas:** {counts['versions_total']}",
        f"- **Ocorrências relevantes/duvidosas exportadas:** {len(rows)}",
        f"- **CSV:** `{csv_path}`",
        "",
    ]
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return md_path, csv_path
