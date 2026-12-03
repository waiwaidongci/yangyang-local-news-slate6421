"""Evaluate story freshness and produce an explainable news relevance order."""

import math
from collections import Counter
from dataclasses import dataclass

from . import rules, stories


@dataclass(frozen=True)
class RankedStory:
    story: stories.Story
    age_hours: float
    urgency_points: float
    freshness_points: float
    confidence_points: float

    @property
    def score(self):
        return self.urgency_points + self.freshness_points + self.confidence_points

    def wire(self):
        item = self.story
        return {
            "story_id": item.story_id, "revision": item.revision, "headline": item.headline,
            "district": item.district, "category": item.category, "publisher": item.publisher,
            "cluster": item.cluster, "score": round(self.score, 6), "age_hours": round(self.age_hours, 6),
            "score_components": {
                "urgency": self.urgency_points, "freshness": round(self.freshness_points, 6),
                "confidence": self.confidence_points,
            },
        }


def age_hours(item, when):
    return (when - stories.time(item.observed_at, "observed_at")).total_seconds() / 3600


def eligibility(item, rule, when):
    if item.status != "ready":
        return "withdrawn" if item.status == "withdrawn" else "not-ready"
    age = age_hours(item, when)
    if age < 0:
        return "not-yet-observed"
    if age > rule.max_age_hours or when >= stories.time(item.expires_at, "expires_at"):
        return "expired"
    return rules.scope_reason(item, rule)


def score(item, rule, when):
    age = age_hours(item, when)
    return RankedStory(
        item, age, 11 * item.urgency,
        26 * math.pow(2, -age / rule.freshness_half_life_hours), item.confidence * 0.19,
    )


def order(ranked):
    return -ranked.score, ranked.age_hours, ranked.story.story_id


def evaluate(all_stories, rule, when):
    results, excluded = [], Counter()
    for item in all_stories:
        reason = eligibility(item, rule, when)
        if reason:
            excluded[reason] += 1
        else:
            results.append(score(item, rule, when))
    return sorted(results, key=order), dict(sorted(excluded.items()))


def context(db, data):
    return (rules.get(db, {"edition": data.get("edition")}), stories.time(data.get("as_of"), "as_of"))


def report(db, data):
    rule, when = context(db, data)
    limit = stories.count(data.get("limit", 30), "limit", 1, 200)
    live = stories.current(db)
    ranked, excluded = evaluate(live, rule, when)
    return {
        "edition": rule.edition, "rule_revision": rule.revision, "as_of": data["as_of"],
        "eligible": len(ranked), "excluded": excluded,
        "items": [item.wire() for item in ranked[:limit]],
    }


def explain(db, data):
    rule, when = context(db, data)
    item = stories.Story(**stories.get(db, {"story_id": data.get("story_id")}))
    reason = eligibility(item, rule, when)
    return {
        "edition": rule.edition, "eligible": reason is None, "story_id": item.story_id,
        "story_revision": item.revision, "reason": reason,
        "ranking": None if reason else score(item, rule, when).wire(),
    }


def district_candidates(db, data):
    rule, when = context(db, data)
    district = stories.code(data.get("district"), "district")
    if district not in rule.districts:
        raise ValueError("district is outside this edition")
    limit = stories.count(data.get("limit", 10), "limit", 1, 50)
    source = [item for item in stories.current(db) if item.district == district]
    ranked, excluded = evaluate(source, rule, when)
    return {
        "edition": rule.edition, "district": district, "eligible": len(ranked),
        "source_story_count": len(source), "reasons": excluded,
        "items": [item.wire() for item in ranked[:limit]],
    }


def freshness_bands(db, data):
    rule, when = context(db, data)
    candidates, reasons = evaluate(stories.current(db), rule, when)
    bands = {"under_half_life": 0, "under_two_half_lives": 0, "older": 0}
    for row in candidates:
        fraction = row.age_hours / rule.freshness_half_life_hours
        if fraction <= 1:
            bands["under_half_life"] += 1
        elif fraction <= 2:
            bands["under_two_half_lives"] += 1
        else:
            bands["older"] += 1
    return {"edition": rule.edition, "half_life_hours": rule.freshness_half_life_hours,
            "ineligible_by_reason": reasons, "eligible_bands": bands}

def cluster_candidates(db, data):
    rule, when = context(db, data)
    cluster = stories.code(data.get("cluster"), "cluster")
    candidates = [item for item in stories.current(db) if item.cluster == cluster]
    ranked, excluded = evaluate(candidates, rule, when)
    representatives = [item.wire() for item in ranked]
    districts = Counter(item.story.district for item in ranked)
    return {
        "edition": rule.edition,
        "cluster": cluster,
        "eligible_count": len(ranked),
        "reported_count": len(candidates),
        "preferred_story": representatives[0] if representatives else None,
        "alternatives": representatives[1:],
        "excluded": excluded,
        "eligible_by_district": dict(sorted(districts.items())),
        "duplicate_candidates": max(0, len(ranked) - 1),
        "can_supply_slot": bool(ranked),
    }
