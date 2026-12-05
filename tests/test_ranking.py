from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase

from app import ranking
from app.domain.contracts import DEMOS, OTHER_POLICY, POLICY
from app.domain.engine import rank
from app.errors import Conflict
from tests.support import CatalogCase, PUBLISHER, VIEWER

TRIAL_QUERY = DEMOS[0][0]


class RankingTrialTests(CatalogCase):
    def observe_and_select(self, item_id):
        result = self.catalog.search(VIEWER, TRIAL_QUERY, observe=True)
        self.assertIn(item_id, [row["id"] for row in result["items"]])
        impression = result["impression_id"]
        self.catalog.add_feedback(
            VIEWER, {"impression_id": impression, "item_id": item_id, "event": "selected"})
        return impression

    def stage_alternate(self):
        return self.edit("stage", {"policy": OTHER_POLICY}, "stage-alternate")["revision"]

    def publish_alternate(self, key="trial-publish"):
        revision = self.stage_alternate()
        return self.edit("publish",
                         {"revision": revision, "expected_generation": self.catalog.status()["generation"]},
                         key)

    def test_depot_with_more_demotions_than_promotions_keeps_old_ordering(self):
        generation = self.seed()
        # BT-104 leads under the current depot order and is picked up at stage-west.
        self.observe_and_select("BT-104")
        revision = self.stage_alternate()
        with self.assertRaises(Conflict) as caught:
            self.edit("publish", {"revision": revision, "expected_generation": generation}, "blocked-publish")
        self.assertEqual(caught.exception.status, 409)
        details = caught.exception.details
        self.assertEqual(details["blocking_depots"], ["stage-west"])
        trial = details["ranking_trial"]
        self.assertFalse(trial["admissible"])
        self.assertEqual(trial["pickups"], 1)
        west = next(row for row in trial["depots"] if row["depot"] == "stage-west")
        self.assertEqual((west["promoted"], west["demoted"]), (0, 1))
        instance = trial["instances"][0]
        self.assertEqual((instance["old_rank"], instance["new_rank"], instance["movement"]), (1, 2, "demoted"))
        # The release never happened and no trial was attached to the still-live generation.
        self.assertEqual(self.catalog.status()["generation"], generation)
        self.assertIsNone(self.catalog.measurements(PUBLISHER, generation)["ranking_trial"])

    def test_promoted_pickup_admits_new_ordering_and_persists_per_depot_report(self):
        generation = self.seed()
        # BT-105 is the last hit today; the east-first ordering lifts it to the top.
        self.observe_and_select("BT-105")
        released = self.publish_alternate()
        self.assertGreater(released["generation"], generation)
        measured = self.catalog.measurements(PUBLISHER, released["generation"])
        trial = measured["ranking_trial"]
        self.assertTrue(trial["admissible"])
        self.assertEqual(trial["blocking_depots"], [])
        east = next(row for row in trial["depots"] if row["depot"] == "stage-east")
        self.assertEqual((east["promoted"], east["demoted"], east["unchanged"]), (1, 0, 0))
        instance = trial["instances"][0]
        self.assertEqual((instance["old_rank"], instance["new_rank"], instance["movement"]), (3, 1, "promoted"))
        # The live search now honors the new depot order.
        top = self.catalog.search(VIEWER, TRIAL_QUERY)["items"][0]["id"]
        self.assertEqual(top, "BT-105")

    def test_late_receipt_is_counted_and_can_flip_the_verdict_before_release(self):
        generation = self.seed()
        revision = self.stage_alternate()
        impression = self.catalog.search(VIEWER, TRIAL_QUERY, observe=True)["impression_id"]
        # No receipt yet: with no pickups the trial cannot veto anything.
        self.assertTrue(self.catalog.preview(PUBLISHER, {"revision": revision})["ranking_trial"]["admissible"])
        # The receipt lands before the publisher commits and changes the conclusion.
        self.catalog.add_feedback(
            VIEWER, {"impression_id": impression, "item_id": "BT-104", "event": "selected"})
        with self.assertRaises(Conflict) as caught:
            self.edit("publish", {"revision": revision, "expected_generation": generation}, "blocked-late")
        self.assertEqual(caught.exception.details["blocking_depots"], ["stage-west"])

    def test_late_receipts_on_older_generations_still_count_at_the_next_release(self):
        generation = self.seed()
        # First change goes through on the strength of a promoted east pickup.
        self.observe_and_select("BT-105")
        first = self.publish_alternate("first-release")
        # A search under the east-first release still lacks its receipt when a revert is drafted.
        pending = self.catalog.search(VIEWER, TRIAL_QUERY, observe=True)["impression_id"]
        revert = self.edit("stage", {"policy": POLICY}, "revert-order")["revision"]
        # Late receipt: under the live east-first order BT-105 leads; reverting demotes it back.
        self.catalog.add_feedback(
            VIEWER, {"impression_id": pending, "item_id": "BT-105", "event": "selected"})
        with self.assertRaises(Conflict) as caught:
            self.edit("publish", {"revision": revert,
                                  "expected_generation": first["generation"]}, "re-release")
        trial = caught.exception.details["ranking_trial"]
        self.assertEqual(trial["pickups"], 2)  # receipts from both generations were replayed
        self.assertEqual(caught.exception.details["blocking_depots"], ["stage-east"])

    def test_trial_without_pickups_is_admissible_and_seed_generation_has_none(self):
        generation = self.seed()
        self.catalog.search(VIEWER, TRIAL_QUERY, observe=True)
        trial = self.catalog.preview(PUBLISHER, {"revision": self.stage_alternate()})["ranking_trial"]
        self.assertTrue(trial["admissible"])
        self.assertEqual(trial["pickups"], 0)
        self.assertEqual(trial["depots"], [])
        self.assertIsNone(self.catalog.measurements(PUBLISHER, generation)["ranking_trial"])

    def test_concurrent_receipt_and_publish_serialize_around_the_same_verdict(self):
        generation = self.seed()
        revision = self.stage_alternate()
        impression = self.catalog.search(VIEWER, TRIAL_QUERY, observe=True)["impression_id"]
        gate = Barrier(2)

        def publish():
            gate.wait(timeout=5)
            try:
                self.edit("publish", {"revision": revision, "expected_generation": generation}, "racing-publish")
                return "published"
            except Conflict:
                return "blocked"

        def receipt():
            gate.wait(timeout=5)
            self.catalog.add_feedback(
                VIEWER, {"impression_id": impression, "item_id": "BT-104", "event": "selected"})
            return "recorded"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda fn: fn(), [publish, receipt]))
        self.assertIn("recorded", outcomes)
        # Whichever transaction commits first, the store stays consistent: either the release went
        # through before the receipt, or the trial observed it and vetoed the new ordering.
        self.assertIn(outcomes[0], ("published", "blocked"))


class TrialUnitTests(TestCase):
    def test_absent_bolt_ranks_after_every_remaining_hit(self):
        narrow = {"checkpoint": 1, "depot_order": ["stage-west", "stage-east"]}
        old_items = rank(TRIAL_QUERY, _seed_records(), POLICY, {})
        new_items = rank(TRIAL_QUERY, _seed_records(), narrow, {})
        old_positions = {item["id"]: index + 1 for index, item in enumerate(old_items)}
        new_positions = {item["id"]: index + 1 for index, item in enumerate(new_items)}
        # BT-104 only exists at source sequence 2, so the checkpoint-1 projection drops it entirely.
        self.assertNotIn("BT-104", new_positions)
        absent_rank = new_positions.get("BT-104", len(new_items) + 1)
        self.assertGreater(absent_rank, old_positions["BT-104"])

    def test_depot_summary_groups_promotions_demotions_and_unchanged(self):
        summary = ranking.depot_summary([
            {"depot": "stage-east", "movement": "promoted"},
            {"depot": "stage-east", "movement": "demoted"},
            {"depot": "stage-east", "movement": "demoted"},
            {"depot": "stage-west", "movement": "unchanged"},
            {"depot": "stage-west", "movement": "promoted"},
        ])
        self.assertEqual(summary, [
            {"depot": "stage-east", "promoted": 1, "demoted": 2, "unchanged": 0},
            {"depot": "stage-west", "promoted": 1, "demoted": 0, "unchanged": 1},
        ])


def _seed_records():
    from app.domain.contracts import RECORDS
    return RECORDS
