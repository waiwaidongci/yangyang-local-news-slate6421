import sqlite3
import unittest

from service.domain import rules, stories, workflow


AS_OF = "2026-12-03T10:00:00Z"
STORY = {
    "story_id": "library", "revision": 1, "headline": "Library opens study rooms",
    "district": "north", "category": "library", "publisher": "civic",
    "cluster": "study-room", "observed_at": "2026-12-03T09:00:00Z",
    "expires_at": "2026-12-04T09:00:00Z", "urgency": 2, "confidence": 91, "status": "ready",
}
RULE = {
    "edition": "midday", "revision": 1, "districts": ["north", "south"], "slots": 3,
    "max_per_topic": 1, "max_per_publisher": 1, "min_districts": 2,
    "confidence_floor": 60, "max_age_hours": 72, "freshness_half_life_hours": 12,
}


def sample(story_id, **attributes):
    return {**STORY, "story_id": story_id, "cluster": story_id, **attributes}


class Desk(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        workflow.configure(self.db)
        self.addCleanup(self.db.close)
        rules.publish(self.db, RULE)
        stories.publish(self.db, STORY)
        self.ask = {"edition": "midday", "as_of": AS_OF}


class StoryTests(Desk):
    def test_ready_story_is_the_latest_version(self):
        stored = stories.get(self.db, STORY)
        self.assertEqual(stored["headline"], STORY["headline"])
        self.assertEqual(stored["status"], "ready")
        self.assertEqual(len(stories.current(self.db)), 1)

    def test_replays_preserve_one_history_row(self):
        stories.publish(self.db, STORY)
        self.assertEqual([article["revision"] for article in stories.history(self.db, STORY)["revisions"]], [1])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            stories.publish(self.db, {**STORY, "urgency": 4})
        self.assertEqual(stories.get(self.db, STORY)["urgency"], 2)

    def test_time_ranges_reject_bad_expiry_and_format(self):
        variants = [(AS_OF.replace("Z", "+00:00"), "ending"), ("2026-12-03T09:00:00Z", "expiration"),
                    ("2026-12-20T09:00:00Z", "expiration")]
        for expires, message in variants:
            with self.subTest(expires=expires), self.assertRaisesRegex(ValueError, message):
                stories.publish(self.db, sample("broken", expires_at=expires))
        self.assertEqual(len(stories.current(self.db)), 1)

    def test_invalid_story_fields_fail_before_persistence(self):
        for field, value in (("confidence", 103), ("urgency", True), ("category", "CAPS"), ("headline", "")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                stories.publish(self.db, sample("broken", **{field: value}))
        self.assertEqual(len(stories.current(self.db)), 1)

    def test_reinstatement_requires_written_correction(self):
        stories.publish(self.db, {**STORY, "revision": 2, "status": "withdrawn"})
        with self.assertRaisesRegex(ValueError, "reinstatement"):
            stories.publish(self.db, {**STORY, "revision": 3})
        restored = stories.correction(self.db, {"story_id": "library", "revision": 3,
                                                "status": "ready", "correction_note": "District verified."})
        self.assertEqual(restored["revision"], 3)
        self.assertEqual(restored["status"], "ready")
        self.assertEqual(stories.get(self.db, {"story_id": "library", "revision": 2})["status"], "withdrawn")

    def test_correction_rejects_note_only_and_version_gaps(self):
        request = {"story_id": "library", "revision": 2, "correction_note": "Changed"}
        with self.assertRaisesRegex(ValueError, "specify"):
            stories.correction(self.db, request)
        with self.assertRaisesRegex(ValueError, "current"):
            stories.correction(self.db, {**request, "revision": 4, "headline": "Other"})
        fixed = stories.correction(self.db, {**request, "headline": "Study rooms reopen"})
        self.assertEqual(fixed["headline"], "Study rooms reopen")
        self.assertEqual(len(stories.history(self.db, STORY)["revisions"]), 2)
