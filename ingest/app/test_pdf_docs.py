import os
import unittest
from pathlib import Path

from app.ingest import embedding_model, is_rate_limit, retry_delay_seconds
from app.pdf_docs import (
    KEEP_METHOD,
    TABLE_METHOD,
    TEXT_METHOD,
    chunk_pdf,
    list_pdfs,
    pages_from_pdf,
    split_table,
    split_text,
)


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

    def test_table_lines_split_on_period_space(self) -> None:
        pieces = split_table("Radio A. Radio B. Radio C")
        self.assertEqual(pieces, ["Radio A", "Radio B", "Radio C"])

    def test_short_text_is_kept_whole(self) -> None:
        pieces, method = split_text("Short catalog line.", count_tokens=lambda text: 4)
        self.assertEqual(pieces, ["Short catalog line."])
        self.assertEqual(method, KEEP_METHOD)

    def test_long_text_splits_into_sentences(self) -> None:
        pieces, method = split_text(
            "The radio is a handheld set. It uses a published UHF band.",
            count_tokens=lambda text: 80,
        )
        self.assertEqual(method, TEXT_METHOD)
        self.assertGreaterEqual(len(pieces), 2)
        self.assertTrue(any("handheld" in piece for piece in pieces))
        self.assertTrue(any("UHF" in piece for piece in pieces))

    def test_chunks_keep_the_source_file_page_and_heading(self) -> None:
        chunks = chunk_pdf(MANUAL)
        self.assertGreater(len(chunks), 10)
        self.assertTrue(all(chunk["source"] == MANUAL.name for chunk in chunks))
        self.assertTrue(all(int(chunk["page"]) >= 1 for chunk in chunks))
        self.assertTrue(any(chunk["headings"] for chunk in chunks))
        self.assertTrue(any(chunk["split_method"] == TABLE_METHOD for chunk in chunks))
        blob = "\n".join(str(chunk["text"]) for chunk in chunks)
        self.assertIn("ELB-ELYNX-PNR1000", blob)
        self.assertIn("https://www.elbitsystems.com", blob)

    def test_rate_limit_retry_delay_uses_the_api_hint(self) -> None:
        error = Exception("429 RESOURCE_EXHAUSTED. Please retry in 8.116150486s.")
        self.assertTrue(is_rate_limit(error))
        self.assertAlmostEqual(retry_delay_seconds(error), 9.116150486)

    def test_retired_embedding_model_name_is_replaced(self) -> None:
        previous = os.environ.get("EMBEDDING_MODEL")
        try:
            os.environ["EMBEDDING_MODEL"] = "text-embedding-004"
            self.assertEqual(embedding_model(), "gemini-embedding-001")
            os.environ["EMBEDDING_MODEL"] = "gemini-embedding-001"
            self.assertEqual(embedding_model(), "gemini-embedding-001")
            os.environ.pop("EMBEDDING_MODEL")
            self.assertEqual(embedding_model(), "gemini-embedding-001")
        finally:
            if previous is None:
                os.environ.pop("EMBEDDING_MODEL", None)
            else:
                os.environ["EMBEDDING_MODEL"] = previous


if __name__ == "__main__":
    unittest.main()
