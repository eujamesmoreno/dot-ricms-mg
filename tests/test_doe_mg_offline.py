import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.doe.classifier import classify_norm
from src.doe.scraper import unwrap_pdf_bytes
from src.doe.segmenter import SegmentedNorm


class TestDoeMgOffline(unittest.TestCase):
    def test_unwrap_pdf_bytes_strips_leading_notice(self) -> None:
        raw = b"<br /><b>Notice</b>: session already started %PDF-1.4\nbody\n%%EOF"
        self.assertEqual(unwrap_pdf_bytes(raw), b"%PDF-1.4\nbody\n%%EOF")

    def test_classifier_matches_both_ricms_mg_decrees(self) -> None:
        n1 = SegmentedNorm(
            norm_type="DECRETO",
            norm_number="49.000",
            norm_date="2026-12-22",
            start_page=1,
            end_page=2,
            text="DECRETO Nº 49.000. Altera o Decreto nº 48.589/2023 (RICMS-MG).",
            segmentation_status="ok",
        )
        r1 = classify_norm(n1)
        self.assertEqual(r1.classification, "relevante_direta")
        self.assertIn("Decreto 48.589/2023", r1.matched_terms)

        n2 = SegmentedNorm(
            norm_type="DECRETO",
            norm_number="48.300",
            norm_date="2021-12-22",
            start_page=1,
            end_page=2,
            text="DECRETO Nº 48.300. Altera o Decreto nº 43.080/2002 (RICMS-MG).",
            segmentation_status="ok",
        )
        r2 = classify_norm(n2)
        self.assertEqual(r2.classification, "relevante_direta")
        self.assertIn("Decreto 43.080/2002", r2.matched_terms)

    def test_classifier_matches_ufemg(self) -> None:
        norm = SegmentedNorm(
            norm_type="RESOLUCAO",
            norm_number="5.900",
            norm_date="2026-12-22",
            start_page=5,
            end_page=5,
            text="RESOLUÇÃO SEF Nº 5.900. Divulga o valor da Unidade Fiscal do Estado de Minas Gerais (UFEMG) para 2027.",
            segmentation_status="ok",
        )
        res = classify_norm(norm)
        self.assertEqual(res.classification, "relevante_direta")
        self.assertIn("UFEMG", res.matched_terms)


if __name__ == "__main__":
    unittest.main()
