import unittest

from app.telegram import WELCOME, handle_updates


class TelegramUpdateTest(unittest.TestCase):
    def test_start_does_not_call_the_assistant(self) -> None:
        sent = []

        def ask(text: str) -> dict:
            raise AssertionError(text)

        offset = handle_updates(
            [{"update_id": 4, "message": {"chat": {"id": 9}, "text": "/start"}}],
            ask=ask,
            send=lambda chat_id, text: sent.append((chat_id, text)),
        )
        self.assertEqual(offset, 5)
        self.assertEqual(sent, [(9, WELCOME)])

    def test_text_is_sent_to_the_assistant_and_back(self) -> None:
        sent = []

        def ask(text: str) -> dict:
            self.assertEqual(text, "How many are on hand?")
            return {"answer": "Training on hand is 1."}

        offset = handle_updates(
            [
                {"update_id": 1, "message": {"chat": {"id": 3}}},
                {
                    "update_id": 2,
                    "message": {"chat": {"id": 3}, "text": "How many are on hand?"},
                },
            ],
            ask=ask,
            send=lambda chat_id, text: sent.append((chat_id, text)),
        )
        self.assertEqual(offset, 3)
        self.assertEqual(sent, [(3, "Training on hand is 1.")])


if __name__ == "__main__":
    unittest.main()
