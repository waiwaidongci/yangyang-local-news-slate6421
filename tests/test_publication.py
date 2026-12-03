import json
from pathlib import Path

from service.domain import publication, rules, stories, workflow

from tests.test_stories import Desk, RULE, STORY, sample


class PublicationTests(Desk):
    def publishable(self):
        stories.publish(self.db, sample("south", district="south", publisher="parks", category="markets"))
        return {**self.ask, "version": 1, "expected_rule_revision": 1}

    def test_floor_failure_does_not_create_an_edition(self):
        with self.assertRaisesRegex(ValueError, "district floor"):
            publication.publish(self.db, {**self.ask, "version": 1, "expected_rule_revision": 1})
        self.assertEqual(publication.history(self.db, self.ask)["versions"], [])
        self.assertEqual(publication.live_feed(self.db, self.ask)["items"], [])

    def test_replay_keeps_archive_and_conflicting_rule_fails(self):
        data = self.publishable()
        released = publication.publish(self.db, data)
        self.assertEqual(publication.publish(self.db, data), released)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            publication.publish(self.db, {**data, "expected_rule_revision": 2})
        self.assertEqual(len(publication.history(self.db, self.ask)["versions"]), 1)

    def test_withdrawn_story_is_hidden_from_live_and_kept_in_archive(self):
        data = self.publishable()
        publication.publish(self.db, data)
        stories.publish(self.db, {**STORY, "revision": 2, "status": "withdrawn"})
        live = publication.live_feed(self.db, self.ask)
        self.assertEqual(live["removed"], [{"story_id": "library", "reason": "withdrawn"}])
        self.assertTrue(live["republish_recommended"])
        self.assertEqual(len(publication.archive(self.db, data)["items"]), 2)

    def test_stale_rule_cannot_trigger_new_publication(self):
        data = self.publishable()
        publication.publish(self.db, data)
        rules.publish(self.db, {**RULE, "revision": 2, "min_districts": 1})
        with self.assertRaisesRegex(ValueError, "rule changed"):
            publication.publish(self.db, {**data, "version": 2})
        advanced = publication.publish(self.db, {**data, "version": 2, "expected_rule_revision": 2})
        self.assertEqual(advanced["version"], 2)
        self.assertEqual(advanced["rule_revision"], 2)

    def test_stricter_slot_rule_suppresses_frozen_extra_slot(self):
        data = self.publishable()
        publication.publish(self.db, data)
        rules.publish(self.db, {**RULE, "revision": 2, "slots": 1, "min_districts": 1})
        live = publication.live_feed(self.db, self.ask)
        report = publication.latest_delivery(self.db, self.ask)
        self.assertEqual(len(live["items"]), 1)
        self.assertEqual(live["removed"][0]["reason"], "slots-full")
        self.assertTrue(report["refresh_needed"])
        self.assertEqual(report["planned_slots"], 1)

    def test_publications_cannot_go_back_in_time(self):
        data = self.publishable()
        publication.publish(self.db, data)
        with self.assertRaisesRegex(ValueError, "backward"):
            publication.publish(self.db, {**data, "version": 2, "as_of": "2026-12-03T09:18:00Z"})
        self.assertEqual(publication.history(self.db, self.ask)["current_version"], 1)

    def test_demo_replays_and_archive_diff_is_deterministic(self):
        self.db.execute("ROLLBACK")
        demo = Path(__file__).resolve().parents[1] / "fixtures" / "demo.json"
        for step in json.loads(demo.read_text()):
            with self.subTest(action=step["action"]):
                with self.db:
                    result = workflow.ACTIONS[step["action"]](self.db, step["data"])
                self.assertEqual({k: result[k] for k in step["expect"]}, step["expect"])

    def test_valid_correction_is_suppressed_and_republication_uses_new_headline(self):
        data = self.publishable()
        publication.publish(self.db, data)
        stories.correction(self.db, {"story_id": "library", "revision": 2, "headline": "Study rooms now open",
                                     "correction_note": "Desk supplied revised hours."})
        first_feed = publication.live_feed(self.db, data)
        self.assertEqual(first_feed["removed"], [{"story_id": "library", "reason": "revision-changed"}])
        prior = publication.archive(self.db, data)
        second = publication.publish(self.db, {**data, "version": 2})
        after = publication.live_feed(self.db, data)
        self.assertEqual(len(first_feed["items"]), 1)
        self.assertEqual(after["removed"], [])
        self.assertTrue(any(row["headline"] == "Study rooms now open" for row in after["items"]))
        self.assertTrue(any(row["headline"] == STORY["headline"] for row in prior["items"]))
        self.assertEqual(second["version"], 2)
        delta = publication.slot_diff(self.db, {**data, "from_version": 1, "to_version": 2})
        self.assertEqual(delta["changed_slot_or_revision"], ["library"])

    def test_delivery_before_publication_time_is_rejected(self):
        data = self.publishable()
        publication.publish(self.db, data)
        with self.assertRaisesRegex(ValueError, "precedes"):
            publication.live_feed(self.db, {**data, "as_of": "2026-12-03T09:59:59Z"})
        self.assertEqual(len(publication.live_feed(self.db, data)["items"]), 2)
        self.assertEqual(publication.latest_delivery(self.db, data)["occupied_slots"], [1, 2])

    def test_edition_namespaces_keep_publication_counters_independent(self):
        data = self.publishable()
        publication.publish(self.db, data)
        rules.publish(self.db, {**RULE, "edition": "evening", "districts": ["south"], "min_districts": 1})
        evening = publication.publish(self.db, {**data, "edition": "evening"})
        self.assertEqual(evening["version"], 1)
        self.assertEqual(publication.history(self.db, {"edition": "evening"})["current_version"], 1)
        self.assertEqual(publication.history(self.db, {"edition": "missing"})["versions"], [])
        self.assertEqual([row["story_id"] for row in evening["items"]], ["south"])
        self.assertIn("library", [row["story_id"] for row in publication.live_feed(self.db, data)["items"]])

    def test_rules_and_publication_foreign_keys_hold_after_failed_write(self):
        data = self.publishable()
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "rule changed"):
            with self.db:
                publication.publish(self.db, {**data, "expected_rule_revision": 9})
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(publication.history(self.db, data)["versions"], [])
        with self.db:
            result = publication.publish(self.db, data)
        self.assertEqual(result["version"], 1)
        self.assertGreaterEqual(len(result["items"]), 2)
