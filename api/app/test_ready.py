import os
import unittest

from app.ready import readiness


class ReadinessTest(unittest.TestCase):
    def test_health_is_ok_only_when_every_dependency_answers(self) -> None:
        report = readiness(
            chroma=lambda: None,
            ledger=lambda: None,
            gemini=lambda: None,
        )
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["checks"]["chroma"], "ok")

    def test_health_fails_when_the_ledger_is_down(self) -> None:
        def ledger() -> None:
            raise RuntimeError("Training ledger is not ready.")

        report = readiness(
            chroma=lambda: None,
            ledger=ledger,
            gemini=lambda: None,
        )
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["checks"]["ledger"], "Training ledger is not ready.")
        self.assertEqual(report["checks"]["chroma"], "ok")

    def test_missing_gemini_key_is_reported(self) -> None:
        from app.ready import check_gemini

        previous = os.environ.pop("GEMINI_API_KEY", None)
        try:
            with self.assertRaises(RuntimeError):
                check_gemini()
        finally:
            if previous is not None:
                os.environ["GEMINI_API_KEY"] = previous


if __name__ == "__main__":
    unittest.main()
