"""Enforce edition diversity constraints while assembling ranked news slots."""

from collections import Counter
from dataclasses import dataclass, field

from . import ranking, rules, stories


@dataclass
class Slate:
    rule: rules.Rule
    picks: list[ranking.RankedStory] = field(default_factory=list)
    clusters: set[str] = field(default_factory=set)
    districts: Counter = field(default_factory=Counter)
    categories: Counter = field(default_factory=Counter)
    publishers: Counter = field(default_factory=Counter)

    def rejection(self, row):
        item = row.story
        if item.cluster in self.clusters:
            return "duplicate-story-cluster"
        if self.categories[item.category] >= self.rule.max_per_topic:
            return "topic-limit"
        if self.publishers[item.publisher] >= self.rule.max_per_publisher:
            return "publisher-limit"
        return None

    def add(self, row):
        article = row.story
        self.picks.append(row)
        self.clusters.add(article.cluster)
        self.districts[article.district] += 1
        self.categories[article.category] += 1
        self.publishers[article.publisher] += 1

    def full(self):
        return len(self.picks) >= self.rule.slots

    def summary(self):
        return {
            "target_slots": self.rule.slots, "filled_slots": len(self.picks),
            "district_floor": self.rule.min_districts,
            "district_floor_met": len(self.districts) >= self.rule.min_districts,
            "by_district": dict(sorted(self.districts.items())),
            "by_topic": dict(sorted(self.categories.items())),
            "by_publisher": dict(sorted(self.publishers.items())),
        }


def stable_signature(slate):
    return (frozenset(slate.clusters), tuple(sorted(slate.districts)),
            tuple(sorted(slate.categories.items())), tuple(sorted(slate.publishers.items())))


def choose_district_seed(ranked, rule):
    """Try top alternatives by district; bound search work on oversized news feeds."""
    distinct = {}
    for row in ranked:
        bucket = distinct.setdefault(row.story.district, [])
        if len(bucket) < 4:
            bucket.append(row)
    beam = [Slate(rule)]
    for _ in range(rule.min_districts):
        candidates = []
        for partial in beam:
            for district, rows in distinct.items():
                if district in partial.districts:
                    continue
                for row in rows:
                    if partial.rejection(row):
                        continue
                    slate = Slate(rule)
                    for previous in partial.picks:
                        slate.add(previous)
                    slate.add(row)
                    candidates.append(slate)
        if not candidates:
            break
        candidates.sort(key=lambda slate: (-sum(r.score for r in slate.picks),
                                          tuple(sorted(r.story.story_id for r in slate.picks))))
        unique = {}
        for candidate in candidates:
            identity = stable_signature(candidate)
            if identity not in unique:
                unique[identity] = candidate
            if len(unique) >= 30:
                break
        beam = list(unique.values())
    return beam[0]


def build(ranked, rule):
    slate = choose_district_seed(ranked, rule)
    selected = {row.story.story_id for row in slate.picks}
    skipped = Counter()
    for row in ranked:
        if row.story.story_id in selected:
            continue
        reason = slate.rejection(row)
        if reason:
            skipped[reason] += 1
        elif slate.full():
            skipped["slots-full"] += 1
        else:
            slate.add(row)
    ordered = sorted(slate.picks, key=ranking.order)
    items = [{"slot": offset, **row.wire()} for offset, row in enumerate(ordered, 1)]
    return {"items": items, "selection": slate.summary(), "unselected": dict(sorted(skipped.items()))}


def preview(db, data):
    rule, when = ranking.context(db, data)
    source = stories.current(db)
    ranks, excluded = ranking.evaluate(source, rule, when)
    return {
        "edition": rule.edition, "rule_revision": rule.revision, "as_of": data["as_of"],
        "eligible_count": len(ranks), "initial_exclusions": excluded, **build(ranks, rule),
    }


def coverage(db, data):
    previewed = preview(db, data)
    rule, _ = ranking.context(db, data)
    summary = previewed["selection"]
    return {
        "edition": rule.edition, "rule_revision": rule.revision, "coverage": summary,
        "missing_districts": [district for district in rule.districts if district not in summary["by_district"]],
        "open_slots": rule.slots - summary["filled_slots"], "publish_ready": summary["district_floor_met"],
    }

def suppressed(db, data):
    rule, when = ranking.context(db, data)
    ranked, excluded = ranking.evaluate(stories.current(db), rule, when)
    built = build(ranked, rule)
    included = {row["story_id"] for row in built["items"]}
    state = Slate(rule)
    for row in ranked:
        if row.story.story_id in included:
            state.add(row)
    rows = [
        {"story_id": row.story.story_id, "reason": state.rejection(row) or "slots-full"}
        for row in ranked if row.story.story_id not in included
    ]
    return {"edition": rule.edition, "unavailable": excluded,
            "not_selected": rows, "selected_count": len(included)}
