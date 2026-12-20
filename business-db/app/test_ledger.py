import os
import tempfile
import unittest

from sqlalchemy.orm import sessionmaker

from app.database import add_device, grant_add_devices, identify_admin, init_db, on_hand, record_movement
from app.models import Device


class LedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".sqlite")
        os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{self.tmp.name}"
        self.engine = init_db(retries=1)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()
        self.tmp.close()

    def test_catalog_seeds_twenty_one_devices_with_zero_on_hand(self) -> None:
        devices = self.db.query(Device).all()
        self.assertEqual(len(devices), 21)
        radio = self.db.get(Device, "ELB-ELYNX-PNR1000")
        self.assertIsNotNone(radio)
        self.assertEqual(radio.band, "UHF 225–512 MHz")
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

    def test_only_an_identified_admin_or_granted_user_can_add_a_device(self) -> None:
        with self.assertRaises(PermissionError):
            add_device(
                self.db,
                actor_id="44",
                fields={"sku": "TRAIN-RADIO-1", "name": "Training radio"},
            )
        identify_admin(self.db, "44")
        device = add_device(
            self.db,
            actor_id="44",
            fields={"sku": "TRAIN-RADIO-1", "name": "Training radio"},
        )
        self.assertEqual(device.band, "not in the public catalog")
        grant_add_devices(self.db, actor_id="55", granted_by="44")
        added = add_device(
            self.db,
            actor_id="55",
            fields={"sku": "TRAIN-RADIO-2", "name": "Second training radio", "band": "VHF"},
        )
        self.assertEqual(added.sku, "TRAIN-RADIO-2")
        with self.assertRaises(PermissionError):
            grant_add_devices(self.db, actor_id="66", granted_by="55")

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
