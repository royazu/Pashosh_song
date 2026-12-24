import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.database import (
    add_device,
    delete_device,
    grant_add_devices,
    identify_admin,
    init_db,
    on_hand,
    record_movement,
    set_inventory,
)
from app.models import Device

CATALOG = Path(__file__).with_name("devices.json")


class LedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".sqlite")
        self.catalog = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self.catalog.close()
        shutil.copyfile(CATALOG, self.catalog.name)
        os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{self.tmp.name}"
        os.environ["DEVICES_JSON"] = self.catalog.name
        self.engine = init_db(retries=1)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()
        self.tmp.close()
        os.unlink(self.catalog.name)
        os.environ.pop("DEVICES_JSON", None)

    def test_catalog_seeds_twenty_one_devices_with_zero_on_hand(self) -> None:
        devices = self.db.query(Device).all()
        self.assertEqual(len(devices), 21)
        radio = self.db.get(Device, "ELB-ELYNX-PNR1000")
        self.assertIsNotNone(radio)
        self.assertEqual(radio.band, "UHF 225–512 MHz")
        self.assertEqual(radio.inventory_count, 0)
        self.assertEqual(on_hand(self.db, radio.sku), 0)

    def test_receive_then_issue_updates_the_training_count(self) -> None:
        movement, remaining = record_movement(
            self.db,
            sku="ELB-ELYNX-PNR1000",
            direction="received",
            quantity=2,
            person="training desk",
            note="dummy receipt",
        )
        self.assertEqual(movement.direction, "received")
        self.assertEqual(remaining, 2)
        _, remaining = record_movement(
            self.db,
            sku="ELB-ELYNX-PNR1000",
            direction="issued",
            quantity=1,
            person="trainee",
            note=None,
        )
        self.assertEqual(remaining, 1)

    def test_issue_cannot_exceed_what_was_received(self) -> None:
        with self.assertRaises(ValueError):
            record_movement(
                self.db,
                sku="ELB-ELYNX-PNR1000",
                direction="issued",
                quantity=1,
                person="trainee",
                note=None,
            )

    def _device_fields(self, sku: str, name: str) -> dict:
        return {
            "sku": sku,
            "name": name,
            "manufacturer": "Training works",
            "family": "Train",
            "form_factor": "handheld",
            "band": "VHF",
            "role": "Classroom radio",
            "idf_use": "reported",
            "notes": "Training record only.",
            "sources": ["https://example.com/radio"],
            "inventory_count": 3,
        }

    def test_only_an_identified_admin_or_granted_user_can_add_a_device(self) -> None:
        with self.assertRaises(PermissionError):
            add_device(
                self.db,
                actor_id="44",
                fields=self._device_fields("TRAIN-RADIO-1", "Training radio"),
            )
        identify_admin(self.db, "44")
        with self.assertRaises(ValueError):
            add_device(
                self.db,
                actor_id="44",
                fields={"sku": "TRAIN-RADIO-1", "name": "Training radio"},
            )
        device = add_device(
            self.db,
            actor_id="44",
            fields=self._device_fields("TRAIN-RADIO-1", "Training radio"),
        )
        self.assertEqual(device.band, "VHF")
        self.assertEqual(device.inventory_count, 3)
        catalog = json.loads(Path(self.catalog.name).read_text(encoding="utf-8"))
        self.assertEqual(catalog[-1]["sku"], "TRAIN-RADIO-1")
        self.assertEqual(catalog[-1]["inventory_count"], 3)
        grant_add_devices(self.db, actor_id="55", granted_by="44")
        added = add_device(
            self.db,
            actor_id="55",
            fields=self._device_fields("TRAIN-RADIO-2", "Second training radio"),
        )
        self.assertEqual(added.sku, "TRAIN-RADIO-2")
        with self.assertRaises(PermissionError):
            grant_add_devices(self.db, actor_id="66", granted_by="55")

    def test_admin_can_set_inventory_and_delete_a_device(self) -> None:
        identify_admin(self.db, "44")
        add_device(
            self.db,
            actor_id="44",
            fields=self._device_fields("TRAIN-RADIO-1", "Training radio"),
        )
        updated = set_inventory(
            self.db, actor_id="44", sku="TRAIN-RADIO-1", inventory_count=7
        )
        self.assertEqual(updated.inventory_count, 7)
        catalog = json.loads(Path(self.catalog.name).read_text(encoding="utf-8"))
        stored = next(item for item in catalog if item["sku"] == "TRAIN-RADIO-1")
        self.assertEqual(stored["inventory_count"], 7)
        with self.assertRaises(PermissionError):
            delete_device(self.db, actor_id="99", sku="TRAIN-RADIO-1")
        removed = delete_device(self.db, actor_id="44", sku="TRAIN-RADIO-1")
        self.assertEqual(removed["sku"], "TRAIN-RADIO-1")
        self.assertIsNone(self.db.get(Device, "TRAIN-RADIO-1"))
        catalog = json.loads(Path(self.catalog.name).read_text(encoding="utf-8"))
        self.assertFalse(any(item["sku"] == "TRAIN-RADIO-1" for item in catalog))

    def test_unknown_sku_is_rejected(self) -> None:
        with self.assertRaises(LookupError):
            record_movement(
                self.db,
                sku="NOT-A-SKU",
                direction="received",
                quantity=1,
                person="training desk",
                note=None,
            )


if __name__ == "__main__":
    unittest.main()
