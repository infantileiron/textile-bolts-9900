from unittest import TestCase

from app.domain.contracts import DEMOS, OTHER_POLICY, POLICY, RECORDS, observation
from app.domain.engine import evaluate
from app.domain.workflow import apply


def merge(records, outcome):
    updated = {row["id"]: row for row in records}
    updated.update({row["id"]: row for row in outcome.get("changes", [])})
    return list(updated.values())


class BoltTests(TestCase):
    def test_demos(self):
        for query, expected in DEMOS:
            items = evaluate(query, RECORDS, POLICY, {})["items"]
            self.assertEqual(items[0]["id"] if items else None, expected)

    def test_delayed_and_duplicate_events(self):
        attrs = observation(2, "gray", "twill", 160, 22, "stage-west")
        attrs.pop("seq")
        outcome = apply("index_event", {"id": "BT-101", "seq": 2, "op": "upsert", "attributes": attrs},
                        RECORDS, POLICY, {})
        self.assertEqual(outcome["response"]["reason"], "stale_sequence")
        with self.assertRaises(ValueError):
            apply("index_event", {"id": "BT-101", "seq": 7, "op": "upsert", "attributes": attrs}, RECORDS, POLICY, {})
        same = dict(RECORDS[0]["revisions"][-1])
        same.pop("seq")
        outcome = apply("index_event", {"id": "BT-101", "seq": 7, "op": "upsert", "attributes": same},
                        RECORDS, POLICY, {})
        self.assertEqual(outcome["response"]["reason"], "duplicate_sequence")

    def test_tombstone_stays_removed_after_rollback(self):
        changes = apply("index_event", {"id": "BT-104", "seq": 8, "op": "withdraw"}, RECORDS, POLICY, {})
        records = merge(RECORDS, changes)
        candidate = dict(RECORDS[3]["revisions"][0])
        candidate.pop("seq")
        retry = apply("index_event", {"id": "BT-104", "seq": 9, "op": "upsert", "attributes": candidate},
                      records, POLICY, {})
        self.assertEqual(retry["response"]["reason"], "permanent_tombstone")
        result = evaluate(DEMOS[0][0], records, OTHER_POLICY, {})
        self.assertNotIn("BT-104", [row["id"] for row in result["items"]])

    def test_historical_width_is_clamped_to_current_cut(self):
        query = {**DEMOS[1][0], "text": "BT-101", "length_m": 18}
        self.assertEqual(evaluate(query, RECORDS, OTHER_POLICY, {})["items"], [])
        result = evaluate({**query, "length_m": 17}, RECORDS, OTHER_POLICY, {})["items"][0]
        self.assertEqual((result["indexed_seq"], result["length_m"]), (1, 17))

    def test_forward_checkpoint_controls_event_visibility(self):
        attrs = {"color": "gold", "weave": "twill", "width_cm": 160, "length_m": 20, "depot": "stage-east"}
        result = apply("index_event", {"id": "BT-106", "seq": 8, "op": "upsert", "attributes": attrs},
                       RECORDS, POLICY, {})
        records = merge(RECORDS, result)
        self.assertEqual(evaluate(DEMOS[3][0], records, POLICY, {})["items"], [])
        advanced = apply("set_checkpoint", {"checkpoint": 8}, records, POLICY, {})["policy"]
        self.assertEqual(evaluate(DEMOS[3][0], records, advanced, {})["items"][0]["id"], "BT-106")
        with self.assertRaises(ValueError):
            apply("set_checkpoint", {"checkpoint": 100}, records, advanced, {})

    def test_reservation_blocks_only_overlapping_interval(self):
        request = {"id": "BT-104", "ticket": "load-41", "width_cm": 145, "length_m": 15, "start": 600, "end": 630}
        records = merge(RECORDS, apply("reserve_bolt", request, RECORDS, POLICY, {}))
        self.assertEqual(apply("reserve_bolt", request, records, POLICY, {})["response"]["status"], "already_held")
        self.assertNotIn("BT-104", [row["id"] for row in evaluate(DEMOS[0][0], records, POLICY, {})["items"]])
        result = evaluate({**DEMOS[0][0], "start": 630}, records, POLICY, {})
        self.assertIn("BT-104", [row["id"] for row in result["items"]])
        with self.assertRaises(ValueError):
            apply("reserve_bolt", {**request, "ticket": "load-42"}, records, POLICY, {})
        records = merge(records, apply("release_bolt", {"id": "BT-104", "ticket": "load-41"}, records, POLICY, {}))
        self.assertEqual(evaluate(DEMOS[0][0], records, POLICY, {})["items"][0]["id"], "BT-104")

    def test_malformed_query_and_event_fail(self):
        with self.assertRaises(ValueError):
            evaluate({**DEMOS[0][0], "end": 600}, RECORDS, POLICY, {})
        with self.assertRaises(ValueError):
            apply("index_event", {"id": "BT-104", "seq": 9, "op": "upsert", "attributes": {}}, RECORDS, POLICY, {})
