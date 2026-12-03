from service.domain import ranking, rules, stories

from tests.test_stories import AS_OF, Desk, RULE, sample


class RankingTests(Desk):
    def test_freshness_drops_to_half_after_one_half_life(self):
        rule = rules.get(self.db, self.ask)
        ref = stories.time(AS_OF, "as_of")
        recent = stories.Story.parse(sample("recent", observed_at=AS_OF))
        older = stories.Story.parse(sample("older", observed_at="2026-12-02T22:00:00Z"))
        more = ranking.score(recent, rule, ref)
        less = ranking.score(older, rule, ref)
        self.assertEqual(more.freshness_points, 26)
        self.assertEqual(less.freshness_points, 13)
        self.assertAlmostEqual(more.score - less.score, 13)

    def test_expiry_exact_boundary_is_excluded(self):
        stories.publish(self.db, sample("expire", expires_at=AS_OF))
        response = ranking.explain(self.db, {**self.ask, "story_id": "expire"})
        self.assertEqual(response["reason"], "expired")
        self.assertIsNone(response["ranking"])

    def test_filter_exposes_nonready_future_and_outside_categories(self):
        for fixture in (sample("future", observed_at="2026-12-03T14:00:00Z"),
                        sample("drafty", status="draft"), sample("forbidden-topic", category="sports")):
            stories.publish(self.db, fixture)
        rules.publish(self.db, {**RULE, "revision": 2, "banned_categories": ["sports"]})
        result = ranking.report(self.db, self.ask)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["excluded"], {"category-excluded": 1, "not-ready": 1, "not-yet-observed": 1})

    def test_district_views_cannot_escape_edition_scope(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            ranking.district_candidates(self.db, {**self.ask, "district": "far"})
        summary = ranking.district_candidates(self.db, {**self.ask, "district": "north"})
        self.assertEqual(summary["eligible"], 1)
        self.assertEqual(summary["items"][0]["district"], "north")

    def test_cluster_reports_sorted_alternatives_and_suppressed_drafts(self):
        stories.publish(self.db, sample("urgent", cluster="study-room", urgency=5))
        stories.publish(self.db, sample("late", cluster="study-room", status="draft"))
        data = ranking.cluster_candidates(self.db, {**self.ask, "cluster": "study-room"})
        self.assertEqual(data["preferred_story"]["story_id"], "urgent")
        self.assertEqual([row["story_id"] for row in data["alternatives"]], ["library"])
        self.assertEqual(data["excluded"], {"not-ready": 1})

    def test_ties_sort_by_story_id_and_limit_does_not_change_total(self):
        stories.publish(self.db, sample("aaa"))
        results = ranking.report(self.db, {**self.ask, "limit": 1})
        self.assertEqual(results["eligible"], 2)
        self.assertEqual(results["items"][0]["story_id"], "aaa")
        self.assertEqual(ranking.freshness_bands(self.db, self.ask)["eligible_bands"]["under_half_life"], 2)

    def test_age_window_can_be_tighter_than_expiration(self):
        rules.publish(self.db, {**RULE, "revision": 2, "max_age_hours": 3, "freshness_half_life_hours": 2})
        at_limit = sample("age-limit", observed_at="2026-12-03T07:00:00Z")
        stale = sample("past-limit", observed_at="2026-12-03T06:59:59Z")
        for row in (at_limit, stale):
            stories.publish(self.db, row)
        result = ranking.report(self.db, self.ask)
        self.assertEqual(result["eligible"], 2)
        self.assertEqual(result["excluded"], {"expired": 1})
        self.assertIn("age-limit", [row["story_id"] for row in result["items"]])
        self.assertNotIn("past-limit", [row["story_id"] for row in result["items"]])

    def test_cluster_without_eligible_story_has_no_representative(self):
        stories.publish(self.db, sample("draft", cluster="court-brief", status="draft"))
        result = ranking.cluster_candidates(self.db, {**self.ask, "cluster": "court-brief"})
        self.assertIsNone(result["preferred_story"])
        self.assertEqual(result["reported_count"], 1)
        self.assertEqual(result["excluded"], {"not-ready": 1})
        self.assertEqual(result["alternatives"], [])
        self.assertFalse(result["can_supply_slot"])
        self.assertEqual(result["duplicate_candidates"], 0)
