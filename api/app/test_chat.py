import unittest

from app.chat import answer_question, chat_model, passages_block


class ChatTest(unittest.TestCase):
    def test_empty_search_does_not_call_the_model(self) -> None:
        def search(message: str, *, k: int) -> dict:
            return {"hits": [], "answerable": False, "message": "missing"}

        def complete(question: str, hits: list[dict]) -> str:
            raise AssertionError("model should not be called")

        result = answer_question("unknown radio", k=2, search=search, complete=complete)
        self.assertFalse(result["answerable"])
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["answer"], "missing")

    def test_answer_cites_the_passages_it_was_given(self) -> None:
        hits = [
            {"text": "UHF 225–512 MHz", "source": "idf-technician-manual.pdf", "page": 6}
        ]

        def search(message: str, *, k: int) -> dict:
            return {"hits": hits, "answerable": True, "message": ""}

        def complete(question: str, found: list[dict]) -> str:
            self.assertIn("UHF", passages_block(question, found))
            return "The published band is UHF 225–512 MHz (idf-technician-manual.pdf, page 6)."

        result = answer_question("band?", k=1, search=search, complete=complete)
        self.assertTrue(result["answerable"])
        self.assertEqual(result["citations"], [{"source": "idf-technician-manual.pdf", "page": 6}])
        self.assertIn("UHF", result["answer"])

    def test_chat_model_default(self) -> None:
        import os

        previous = os.environ.pop("CHAT_MODEL", None)
        try:
            self.assertEqual(chat_model(), "gemini-3.5-flash-lite")
        finally:
            if previous is not None:
                os.environ["CHAT_MODEL"] = previous


if __name__ == "__main__":
    unittest.main()
