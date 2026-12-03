from service.domain import rules, stories

from tests.test_stories import Desk, RULE, STORY


class RuleTests(Desk):
    def test_query_uses_latest_policy_and_keeps_immutable_old_snapshot(self):
        rules.publish(self.db, {**RULE, "revision": 2, "slots": 2, "max_age_hours": 24})
        self.assertEqual(rules.get(self.db, self.ask).slots, 2)
        self.assertEqual(rules.get(self.db, {**self.ask, "revision": 1}).slots, 3)
        self.assertEqual(rules.history(self.db, self.ask)["active_revision"], 2)

    def test_revision_cannot_be_skipped_or_modified_in_place(self):
        variants = [(3, "consecutively"), (1, "conflicting")]
        for revision, message in variants:
            with self.subTest(revision=revision), self.assertRaisesRegex(ValueError, message):
                rules.publish(self.db, {**RULE, "revision": revision, "slots": 2})
        self.assertEqual(rules.get(self.db, self.ask).revision, 1)

    def test_duplicate_districts_and_impossible_floor_rejected(self):
        options = [({"districts": ["north", "north"]}, "duplicate"), ({"min_districts": 3}, "min_districts"),
                   ({"slots": False}, "slots"), ({"max_per_topic": 4}, "max_per_topic")]
        for extra, message in options:
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, message):
                rules.Rule.parse({**RULE, **extra})
        self.assertEqual(rules.get(self.db, self.ask).min_districts, 2)

    def test_freshness_cannot_outlive_age_cap(self):
        with self.assertRaisesRegex(ValueError, "freshness"):
            rules.Rule.parse({**RULE, "max_age_hours": 6})
        adjusted = rules.Rule.parse({**RULE, "max_age_hours": 6, "freshness_half_life_hours": 3})
        self.assertEqual(adjusted.freshness_half_life_hours, 3)

    def test_scoping_distinguishes_district_category_and_confidence(self):
        regulation = rules.Rule.parse({**RULE, "banned_categories": ["sports"]})
        results = [(dict(district="outside"), "district-out-of-scope"),
                   (dict(category="sports"), "category-excluded"),
                   (dict(confidence=59), "unconfirmed"),
                   (dict(confidence=60), None)]
        for changes, expected in results:
            with self.subTest(changes=changes):
                story = stories.Story.parse({**STORY, **changes})
                self.assertEqual(rules.scope_reason(story, regulation), expected)

    def test_rule_diff_exposes_changes_and_geography(self):
        rules.publish(self.db, {**RULE, "revision": 2, "districts": ["north", "east"], "slots": 2})
        delta = rules.diff(self.db, {**self.ask, "from_revision": 1, "to_revision": 2})
        self.assertEqual(delta["added_districts"], ["east"])
        self.assertEqual(delta["removed_districts"], ["south"])
        self.assertEqual(delta["changes"]["slots"], {"before": 3, "after": 2})

    def test_historical_rules_keep_reordered_idempotent_scope(self):
        remapped = {**RULE, "districts": ["south", "north"]}
        first = rules.publish(self.db, remapped)
        self.assertEqual(first["districts"], ["north", "south"])
        rules.publish(self.db, {**remapped, "revision": 2, "max_age_hours": 96})
        oldest = rules.read(self.db, {"edition": "midday", "revision": 1})
        newest = rules.read(self.db, {"edition": "midday"})
        self.assertEqual(oldest["max_age_hours"], 72)
        self.assertEqual(newest["max_age_hours"], 96)
        self.assertEqual(len(rules.history(self.db, self.ask)["history"]), 2)
