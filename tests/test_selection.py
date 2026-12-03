from service.domain import rules, selection, stories

from tests.test_stories import Desk, RULE, sample


class SelectionTests(Desk):
    def test_reserves_lower_scoring_district_alternative(self):
        stories.publish(self.db, sample("north-traffic", category="traffic", publisher="routes", urgency=5))
        stories.publish(self.db, sample("south-farm", district="south", category="market", publisher="growers", urgency=1))
        result = selection.preview(self.db, self.ask)
        self.assertTrue(result["selection"]["district_floor_met"])
        self.assertEqual(result["selection"]["by_district"], {"north": 2, "south": 1})
        self.assertEqual([row["slot"] for row in result["items"]], [1, 2, 3])

    def test_top_story_can_be_skipped_for_cross_district_same_cluster(self):
        stories.publish(self.db, sample("north-urgent", cluster="same", category="market", publisher="growers", urgency=5))
        stories.publish(self.db, sample("south-actual", cluster="same", district="south", category="market",
                                        publisher="growers", urgency=1))
        result = selection.preview(self.db, self.ask)
        self.assertEqual({row["story_id"] for row in result["items"]}, {"library", "south-actual"})
        self.assertEqual(result["unselected"], {"duplicate-story-cluster": 1})

    def test_topic_and_publisher_caps_are_hard(self):
        stories.publish(self.db, sample("market", district="south", category="market", publisher="growers"))
        stories.publish(self.db, sample("topic-repeat", category="market", publisher="parks"))
        stories.publish(self.db, sample("publisher-repeat", category="transport", publisher="growers"))
        result = selection.preview(self.db, self.ask)
        self.assertLessEqual(max(result["selection"]["by_publisher"].values()), 1)
        self.assertLessEqual(max(result["selection"]["by_topic"].values()), 1)
        self.assertLess(result["selection"]["filled_slots"], 4)

    def test_missing_required_district_is_explicit(self):
        result = selection.coverage(self.db, self.ask)
        self.assertEqual((result["open_slots"], result["missing_districts"]), (2, ["south"]))
        self.assertIs(result["publish_ready"], False)

    def test_district_floor_and_fill_independently_reported(self):
        stories.publish(self.db, sample("south", publisher="growers", category="market", district="south"))
        result = selection.coverage(self.db, self.ask)
        self.assertIs(result["publish_ready"], True)
        self.assertEqual(result["open_slots"], 1)

    def test_skipped_report_distinguishes_ineligible_and_duplicate(self):
        rules.publish(self.db, {**RULE, "revision": 2, "min_districts": 1})
        stories.publish(self.db, sample("duplicate", cluster="study-room", urgency=1))
        stories.publish(self.db, sample("draft", status="draft"))
        result = selection.suppressed(self.db, self.ask)
        self.assertEqual(result["unavailable"], {"not-ready": 1})
        self.assertEqual(result["not_selected"], [{"story_id": "duplicate", "reason": "duplicate-story-cluster"}])

    def test_outputs_expose_filled_gaps_and_suppression_for_every_eligible_document(self):
        for index, fields in enumerate((
            dict(publisher="city-hall", category="notice", cluster="city-event"),
            dict(publisher="collected", category="notice", cluster="city-event"),
            dict(publisher="growers", district="south", category="markets"),
            dict(publisher="police", district="south", category="traffic"),
            dict(publisher="police", district="south", category="gathering"),
            dict(publisher="remote", district="north", category="education"),
        )):
            stories.publish(self.db, sample(f"eligible-{index}", **fields))
        result = selection.preview(self.db, self.ask)
        skipped = selection.suppressed(self.db, self.ask)
        self.assertEqual(result["selection"]["filled_slots"], 3)
        self.assertEqual(len(skipped["not_selected"]) + len(result["items"]), result["eligible_count"])
        self.assertEqual(len({row["cluster"] for row in result["items"]}), 3)
        self.assertEqual(len({row["publisher"] for row in result["items"]}), 3)
        self.assertEqual(len({row["category"] for row in result["items"]}), 3)
        self.assertEqual(set(row["district"] for row in result["items"]), {"north", "south"})
        self.assertEqual(selection.coverage(self.db, self.ask)["missing_districts"], [])

    def test_build_does_not_mutate_ranked_articles(self):
        from service.domain import ranking

        rule = rules.get(self.db, self.ask)
        ref = stories.time(self.ask["as_of"], "as_of")
        candidates, _ = ranking.evaluate(stories.current(self.db), rule, ref)
        before = [row.wire() for row in candidates]
        slate = selection.build(candidates, rule)
        self.assertEqual(len(slate["items"]), 1)
        self.assertEqual(candidates[0].wire(), before[0])
        self.assertTrue(slate["selection"]["by_district"]["north"])
