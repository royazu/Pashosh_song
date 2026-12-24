import io
import json
import unittest
import urllib.error

from app.agent import (
    assistant_reply,
    dispatch,
    extend_with_tool_result,
    gemini_reply,
    run_agent,
    system_prompt,
)
from app.ledger import record_handover


class _Response:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


class AgentToolTest(unittest.TestCase):
    def test_identified_admin_is_told_they_may_add_devices(self) -> None:
        prompt = system_prompt("en", True)
        self.assertIn("may add devices", prompt)
        self.assertIn("Do not say they lack permission", prompt)

    def test_add_device_requires_an_identified_caller(self) -> None:
        state = {"citations": [], "actions": []}
        text = dispatch(
            "add_device",
            {"sku": "TRAIN-RADIO-1", "name": "Training radio"},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=None,
            state=state,
        )
        self.assertIn("Identify first", text)
        self.assertFalse(state["actions"][0]["ok"])

    def test_add_device_asks_for_missing_fields(self) -> None:
        state = {"citations": [], "actions": []}
        text = dispatch(
            "add_device",
            {"sku": "TRAIN-RADIO-1", "name": "Training radio"},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=None,
            state=state,
            actor_id="44",
        )
        self.assertIn("missing fields", text)
        self.assertIn("manufacturer", text)
        self.assertIn("sources", text)
        self.assertFalse(state["actions"][0]["ok"])

    def test_complete_add_device_posts_every_field(self) -> None:
        captured = {}

        def opener(request, timeout=10):
            captured["body"] = json.loads(request.data.decode())
            return _Response(
                {
                    "sku": "TRAIN-RADIO-1",
                    "name": "Training radio",
                    "band": "VHF",
                    "on_hand": 0,
                }
            )

        state = {"citations": [], "actions": []}
        text = dispatch(
            "add_device",
            {
                "sku": "TRAIN-RADIO-1",
                "name": "Training radio",
                "manufacturer": "Training works",
                "family": "Train",
                "form_factor": "handheld",
                "band": "VHF",
                "role": "Classroom radio",
                "idf_use": "reported",
                "notes": "Training record only.",
                "sources": ["https://example.com/radio"],
            },
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            state=state,
            actor_id="44",
        )
        self.assertEqual(captured["body"]["sku"], "TRAIN-RADIO-1")
        self.assertEqual(captured["body"]["sources"], ["https://example.com/radio"])
        self.assertIn("inventory JSON list", text)
        self.assertEqual(captured["body"]["inventory_count"], 0)
        self.assertTrue(state["actions"][0]["ok"])

    def test_delete_device_requires_an_identified_caller(self) -> None:
        state = {"citations": [], "actions": []}
        text = dispatch(
            "delete_device",
            {"sku": "TRAIN-RADIO-1"},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=None,
            state=state,
        )
        self.assertIn("Identify first", text)
        self.assertFalse(state["actions"][0]["ok"])

    def test_delete_device_posts_the_sku(self) -> None:
        captured = {}

        def opener(request, timeout=10):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode())
            return _Response({"sku": "TRAIN-RADIO-1", "name": "Training radio"})

        state = {"citations": [], "actions": []}
        text = dispatch(
            "delete_device",
            {"sku": "TRAIN-RADIO-1"},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            state=state,
            actor_id="44",
        )
        self.assertIn("/v1/devices/delete", captured["url"])
        self.assertEqual(captured["body"]["sku"], "TRAIN-RADIO-1")
        self.assertEqual(captured["body"]["actor_id"], "44")
        self.assertIn("Deleted TRAIN-RADIO-1", text)
        self.assertTrue(state["actions"][0]["ok"])

    def test_set_inventory_posts_the_count(self) -> None:
        captured = {}

        def opener(request, timeout=10):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode())
            return _Response(
                {
                    "sku": "ELB-ELYNX-PNR1000",
                    "name": "E-LynX PNR-1000",
                    "inventory_count": 6,
                }
            )

        state = {"citations": [], "actions": []}
        text = dispatch(
            "set_inventory",
            {"sku": "ELB-ELYNX-PNR1000", "inventory_count": 6},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            state=state,
            actor_id="44",
        )
        self.assertIn("/v1/devices/ELB-ELYNX-PNR1000/inventory", captured["url"])
        self.assertEqual(captured["body"]["inventory_count"], 6)
        self.assertIn("inventory count of ELB-ELYNX-PNR1000", text)
        self.assertEqual(state["actions"][0]["inventory_count"], 6)

    def test_list_catalog_returns_sku_name_and_band(self) -> None:
        def opener(request, timeout=10):
            self.assertIn("/v1/devices", request.full_url)
            self.assertIn("form_factor=handheld", request.full_url)
            return _Response(
                [
                    {
                        "sku": "ELB-ELYNX-PNR1000",
                        "name": "E-LynX PNR-1000",
                        "form_factor": "handheld",
                        "band": "UHF 225–512 MHz",
                        "inventory_count": 4,
                    }
                ]
            )

        state = {"citations": [], "actions": []}
        text = dispatch(
            "list_catalog",
            {"form_factor": "handheld"},
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            state=state,
        )
        self.assertIn("ELB-ELYNX-PNR1000", text)
        self.assertIn("UHF 225–512 MHz", text)
        self.assertIn("inventory: 4", text)
        self.assertEqual(state["actions"][0]["tool"], "list_catalog")
        self.assertEqual(state["actions"][0]["count"], 1)

    def test_lookup_is_what_the_model_sees_before_it_answers(self) -> None:
        seen = []

        def opener(request, timeout=10):
            self.assertIn("/v1/devices/ELB-ELYNX-PNR1000", request.full_url)
            return _Response(
                {
                    "sku": "ELB-ELYNX-PNR1000",
                    "name": "E-LynX PNR-1000",
                    "band": "UHF 225–512 MHz",
                    "inventory_count": 4,
                    "on_hand": 1,
                }
            )

        def step(history):
            seen.append(history)
            if len(history) == 1:
                return {
                    "type": "tool",
                    "calls": [
                        {
                            "name": "lookup_device",
                            "args": {"sku": "ELB-ELYNX-PNR1000"},
                            "id": "1",
                        }
                    ],
                }
            return {"type": "final", "text": "Training on hand is 1."}

        result = assistant_reply("How many are on hand?", step=step, opener=opener)
        self.assertEqual(result["answer"], "Training on hand is 1.")
        self.assertIn("Inventory count: 4", seen[1][-1]["content"])
        self.assertIn("Training on hand: 1", seen[1][-1]["content"])
        self.assertTrue(result["answerable"])
        self.assertEqual(result["actions"][0]["tool"], "lookup_device")

    def test_record_posts_a_receipt(self) -> None:
        captured = {}

        def opener(request, timeout=10):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode())
            return _Response(
                {
                    "id": 2,
                    "sku": "ELB-ELYNX-PNR1000",
                    "direction": "received",
                    "quantity": 1,
                    "person": "training desk",
                    "note": "second radio",
                    "on_hand": 2,
                }
            )

        state = {"citations": [], "actions": []}
        text = dispatch(
            "record_handover",
            {
                "sku": "ELB-ELYNX-PNR1000",
                "direction": "received",
                "quantity": "1",
                "person": "training desk",
                "note": "second radio",
            },
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            state=state,
        )
        self.assertIn("/v1/movements", captured["url"])
        self.assertEqual(captured["body"]["direction"], "received")
        self.assertEqual(captured["body"]["quantity"], 1)
        self.assertIn("on hand is now 2", text)
        self.assertEqual(state["actions"][0]["on_hand"], 2)

    def test_empty_search_is_not_answerable(self) -> None:
        def search(query: str, *, k: int) -> dict:
            return {"hits": [], "answerable": False, "message": "missing"}

        def step(history):
            if len(history) == 1:
                return {
                    "type": "tool",
                    "calls": [{"name": "search_catalog", "args": {"query": "nope"}, "id": "1"}],
                }
            return {"type": "final", "text": "missing"}

        result = run_agent(
            "nope",
            step=step,
            invoke=lambda name, args, state: dispatch(
                name, args, k=2, search=search, opener=None, state=state
            ),
        )
        self.assertFalse(result["answerable"])
        self.assertEqual(result["citations"], [])

    def test_tool_round_keeps_the_model_content(self) -> None:
        model_content = object()
        tool_content = object()
        history = ["user"]
        extend_with_tool_result(history, model_content, tool_content)
        self.assertIs(history[1], model_content)
        self.assertIs(history[2], tool_content)

    def test_gemini_reply_sends_the_original_tool_call_back(self) -> None:
        signature = "c2lnLWtlZXAtbWU="
        model_content = {
            "role": "model",
            "parts": [
                {
                    "functionCall": {
                        "name": "lookup_device",
                        "args": {"sku": "ELB-ELYNX-PNR1000"},
                    },
                    "thoughtSignature": signature,
                }
            ],
        }

        def opener(request, timeout=10):
            return _Response(
                {
                    "sku": "ELB-ELYNX-PNR1000",
                    "name": "E-LynX PNR-1000",
                    "band": "UHF 225–512 MHz",
                    "inventory_count": 4,
                    "on_hand": 1,
                }
            )

        def generate(contents):
            if len(contents) == 1:
                return {"candidates": [{"content": model_content}]}
            self.assertEqual(contents[1]["parts"][0]["thoughtSignature"], signature)
            self.assertEqual(contents[2]["role"], "user")
            self.assertIn("functionResponse", contents[2]["parts"][0])
            return {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Training on hand is 1."}],
                        }
                    }
                ]
            }

        result = gemini_reply(
            "How many are on hand?",
            k=4,
            search=lambda *args, **kwargs: {},
            opener=opener,
            generate=generate,
        )
        self.assertEqual(result["answer"], "Training on hand is 1.")
        self.assertEqual(result["actions"][0]["tool"], "lookup_device")

    def test_missing_signature_uses_the_documented_fallback(self) -> None:
        from app.agent import _with_signatures

        content = _with_signatures(
            {"role": "model", "parts": [{"functionCall": {"name": "lookup_device", "args": {}}}]}
        )
        self.assertEqual(
            content["parts"][0]["thoughtSignature"],
            "skip_thought_signature_validator",
        )

    def test_unreachable_ledger_port_is_returned_to_the_model(self) -> None:
        def opener(request, timeout=10):
            raise urllib.error.URLError("connection refused")

        result = record_handover(
            "ELB-ELYNX-PNR1000",
            "issued",
            1,
            "trainee",
            None,
            opener=opener,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 503)
        self.assertIn("port is not reachable", result["detail"])

    def test_ledger_error_is_returned_to_the_model(self) -> None:
        def opener(request, timeout=10):
            raise urllib.error.HTTPError(
                request.full_url,
                409,
                "conflict",
                hdrs=None,
                fp=io.BytesIO(b'{"detail":"Cannot issue more than the training ledger has on hand."}'),
            )

        result = record_handover(
            "ELB-ELYNX-PNR1000",
            "issued",
            5,
            "trainee",
            None,
            opener=opener,
        )
        self.assertFalse(result["ok"])
        self.assertIn("Cannot issue", result["detail"])


if __name__ == "__main__":
    unittest.main()
