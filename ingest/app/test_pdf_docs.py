import unittest
from pathlib import Path

from app.pdf_docs import chunk_pages, list_pdfs, pages_from_pdf


ROOT = Path(__file__).resolve().parents[2]
MANUAL = ROOT / "data" / "idf-technician-manual.pdf"


class PdfDocsTest(unittest.TestCase):
    def test_manual_is_the_only_pdf_and_has_catalog_text(self) -> None:
        pdfs = list_pdfs(ROOT / "data")
        self.assertEqual(pdfs, [MANUAL])
        pages = pages_from_pdf(MANUAL)
        self.assertGreater(len(pages), 1)
        blob = "\n".join(text for _, text in pages)
        self.assertIn("not in the public catalog", blob)
        self.assertIn("ELB-ELYNX-PNR1000", blob)
        self.assertIn("מדריך טכנאי תקשורת", blob)

    def test_chunks_keep_the_source_file_and_page(self) -> None:
        pages = pages_from_pdf(MANUAL)
        chunks = chunk_pages(MANUAL.name, pages)
        self.assertGreater(len(chunks), 10)
        self.assertTrue(all(chunk["source"] == MANUAL.name for chunk in chunks))
        self.assertTrue(all(int(chunk["page"]) >= 1 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
