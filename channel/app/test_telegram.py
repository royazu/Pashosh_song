import unittest
import urllib.error

from app.telegram import LANGUAGE_PROMPT, READY, handle_updates, plain_text, telegram_html


class TelegramUpdateTest(unittest.TestCase):
    def test_start_asks_for_a_language_and_does_not_call_the_assistant(self) -> None:
        sent = []

        def ask(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            raise AssertionError(text)

        offset = handle_updates(
            [{"update_id": 4, "message": {"chat": {"id": 9}, "text": "/start"}}],
            ask=ask,
            send=lambda chat_id, text, reply_markup=None: sent.append((chat_id, text, reply_markup)),
            preferences={},
        )
        self.assertEqual(offset, 5)
        self.assertEqual(sent[0][0], 9)
        self.assertEqual(sent[0][1], LANGUAGE_PROMPT)
        self.assertEqual(sent[0][2]["inline_keyboard"][0][0]["callback_data"], "lang:en")

    def test_language_choice_is_remembered_for_the_next_question(self) -> None:
        sent = []
        preferences = {}

        def ask(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            self.assertEqual(text, "How many are on hand?")
            self.assertEqual(language, "en")
            self.assertEqual(actor_id, "3")
            self.assertEqual(history, [])
            return {"answer": "Training on hand is **1**."}

        offset = handle_updates(
            [
                {
                    "update_id": 1,
                    "callback_query": {
                        "id": "cb1",
                        "data": "lang:en",
                        "message": {"chat": {"id": 3}},
                    },
                },
                {"update_id": 2, "message": {"chat": {"id": 3}}},
                {
                    "update_id": 3,
                    "message": {
                        "chat": {"id": 3},
                        "from": {"id": 3},
                        "text": "How many are on hand?",
                    },
                },
            ],
            ask=ask,
            send=lambda chat_id, text, reply_markup=None: sent.append((chat_id, text)),
            preferences=preferences,
        )
        self.assertEqual(offset, 4)
        self.assertEqual(preferences[3], "en")
        self.assertEqual(sent[0], (3, READY["en"]))
        self.assertEqual(sent[1], (3, "Training on hand is **1**."))

    def test_identify_does_not_send_the_secret_to_the_assistant(self) -> None:
        sent = []
        seen = []

        def ask(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            raise AssertionError(text)

        def identify(actor_id: str, secret: str) -> dict:
            seen.append((actor_id, secret))
            return {"role": "admin"}

        handle_updates(
            [
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 8},
                        "from": {"id": 44},
                        "text": "/identify admin training-secret",
                    },
                }
            ],
            ask=ask,
            send=lambda chat_id, text, reply_markup=None: sent.append(text),
            preferences={8: "en"},
            identify=identify,
        )
        self.assertEqual(seen, [("44", "training-secret")])
        self.assertIn("identified as admin", sent[0])
        self.assertNotIn("training-secret", sent[0])

    def test_api_status_and_unreachable_port_are_answered(self) -> None:
        sent = []

        def ask_500(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            raise urllib.error.HTTPError("http://api:8080/v1/chat", 500, "error", hdrs=None, fp=None)

        def ask_port(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            raise urllib.error.URLError("connection refused")

        handle_updates(
            [{"update_id": 1, "message": {"chat": {"id": 5}, "from": {"id": 5}, "text": "hello"}}],
            ask=ask_500,
            send=lambda chat_id, text, reply_markup=None: sent.append(text),
            preferences={5: "en"},
        )
        handle_updates(
            [{"update_id": 2, "message": {"chat": {"id": 5}, "from": {"id": 5}, "text": "hello"}}],
            ask=ask_port,
            send=lambda chat_id, text, reply_markup=None: sent.append(text),
            preferences={5: "en"},
        )
        self.assertEqual(sent[0], "The assistant failed with a server error.")
        self.assertIn("port is not responding", sent[1])

    def test_bold_markers_become_html_and_are_removed_from_plain_text(self) -> None:
        self.assertEqual(telegram_html("on hand is **1**."), "on hand is <b>1</b>.")
        self.assertEqual(telegram_html("a < b & c"), "a &lt; b &amp; c")
        self.assertEqual(plain_text("on hand is **1**."), "on hand is 1.")
        self.assertNotIn("**", telegram_html("broken ** marker"))

    def test_follow_up_includes_the_previous_turn(self) -> None:
        seen = []
        histories = {}

        def ask(text: str, language: str, actor_id: str, history: list | None = None) -> dict:
            seen.append((text, list(history or [])))
            if text == "I want to add a device":
                return {"answer": "What is the SKU?"}
            return {"answer": "What is the name?"}

        handle_updates(
            [
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 7},
                        "from": {"id": 7},
                        "text": "I want to add a device",
                    },
                }
            ],
            ask=ask,
            send=lambda chat_id, text, reply_markup=None: None,
            preferences={7: "en"},
            histories=histories,
        )
        handle_updates(
            [
                {
                    "update_id": 2,
                    "message": {
                        "chat": {"id": 7},
                        "from": {"id": 7},
                        "text": "TRAIN-RADIO-1",
                    },
                }
            ],
            ask=ask,
            send=lambda chat_id, text, reply_markup=None: None,
            preferences={7: "en"},
            histories=histories,
        )
        self.assertEqual(seen[0][1], [])
        self.assertEqual(
            seen[1][1],
            [
                {"role": "user", "content": "I want to add a device"},
                {"role": "assistant", "content": "What is the SKU?"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
