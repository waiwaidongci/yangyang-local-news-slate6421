"""Define versioned editorial constraints for a local recommendation edition."""

import json
from dataclasses import asdict, dataclass

from .stories import code, count


def codes(values, field, limit=30):
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"{field} must be a list of at most {limit} identifiers")
    cleaned = [code(v, field) for v in values]
    if len(set(cleaned)) != len(cleaned):
        raise ValueError(f"{field} contains duplicates")
    return tuple(sorted(cleaned))


@dataclass(frozen=True)
class Rule:
    edition: str
    revision: int
    districts: tuple[str, ...]
    banned_categories: tuple[str, ...]
    slots: int
    max_per_topic: int
    max_per_publisher: int
    min_districts: int
    max_age_hours: int
    confidence_floor: int
    freshness_half_life_hours: int

    @classmethod
    def parse(cls, data):
        districts = codes(data.get("districts"), "districts")
        slots = count(data.get("slots"), "slots", 1, 20)
        if not districts:
            raise ValueError("edition must include one or more districts")
        district_floor = count(data.get("min_districts", 1), "min_districts", 1, min(len(districts), slots))
        age = count(data.get("max_age_hours", 72), "max_age_hours", 1, 336)
        return cls(code(data.get("edition"), "edition"), count(data.get("revision"), "revision", 1),
                   districts, codes(data.get("banned_categories", []), "banned_categories"), slots,
                   count(data.get("max_per_topic", slots), "max_per_topic", 1, slots),
                   count(data.get("max_per_publisher", slots), "max_per_publisher", 1, slots),
                   district_floor, age, count(data.get("confidence_floor", 60), "confidence_floor", 0, 100),
                   count(data.get("freshness_half_life_hours", min(age, 12)), "freshness_half_life_hours", 1, age))

    def wire(self):
        data = asdict(self)
        data["districts"] = list(data["districts"])
        data["banned_categories"] = list(data["banned_categories"])
        return data


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_rules(
            edition TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(edition, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_active_rule(
            edition TEXT PRIMARY KEY, revision INTEGER NOT NULL,
            FOREIGN KEY(edition, revision) REFERENCES news_rules(edition, revision)
        )
    """)


def get(db, data):
    edition = code(data.get("edition"), "edition")
    revision = data.get("revision")
    if revision is None:
        row = db.execute("SELECT revision FROM news_active_rule WHERE edition=?", (edition,)).fetchone()
        revision = row["revision"] if row else None
    if revision is not None:
        count(revision, "revision", 1)
    row = db.execute("SELECT payload FROM news_rules WHERE edition=? AND revision=?", (edition, revision)).fetchone()
    if not row:
        raise ValueError("unknown edition rule revision")
    return Rule.parse(json.loads(row["payload"]))


def read(db, data):
    return get(db, data).wire()


def publish(db, data):
    draft = Rule.parse(data)
    encoded = json.dumps(draft.wire(), separators=(",", ":"))
    live = db.execute("SELECT revision FROM news_active_rule WHERE edition=?", (draft.edition,)).fetchone()
    before = live["revision"] if live else 0
    if before == draft.revision:
        if get(db, {"edition": draft.edition}) != draft:
            raise ValueError("conflicting edition rule revision")
        return draft.wire()
    if draft.revision != before + 1:
        raise ValueError("edition rules must publish consecutively")
    db.execute("INSERT INTO news_rules VALUES(?, ?, ?)", (draft.edition, draft.revision, encoded))
    db.execute("""
        INSERT INTO news_active_rule VALUES(?, ?)
        ON CONFLICT(edition) DO UPDATE SET revision=excluded.revision
    """, (draft.edition, draft.revision))
    return draft.wire()


def history(db, data):
    current = get(db, {"edition": data.get("edition")})
    rows = db.execute("SELECT payload FROM news_rules WHERE edition=? ORDER BY revision", (current.edition,))
    return {"edition": current.edition, "active_revision": current.revision,
            "history": [json.loads(row["payload"]) for row in rows]}


def scope_reason(story, rule):
    if story.district not in rule.districts:
        return "district-out-of-scope"
    if story.category in rule.banned_categories:
        return "category-excluded"
    if story.confidence < rule.confidence_floor:
        return "unconfirmed"
    return None


def summarize(rule):
    return {
        "revision": rule.revision, "slots": rule.slots,
        "topic_ceiling": rule.max_per_topic, "publisher_ceiling": rule.max_per_publisher,
        "district_floor": rule.min_districts, "scope_districts": len(rule.districts),
        "max_age_hours": rule.max_age_hours, "confidence_floor": rule.confidence_floor,
    }

def diff(db, data):
    edition = code(data.get("edition"), "edition")
    start = count(data.get("from_revision"), "from_revision", 1)
    end = count(data.get("to_revision"), "to_revision", start)
    previous = get(db, {"edition": edition, "revision": start}).wire()
    following = get(db, {"edition": edition, "revision": end}).wire()
    changes = {}
    for field in previous:
        if field in ("edition", "revision") or previous[field] == following[field]:
            continue
        changes[field] = {"before": previous[field], "after": following[field]}
    return {
        "edition": edition,
        "from_revision": start,
        "to_revision": end,
        "changes": changes,
        "added_districts": sorted(set(following["districts"]) - set(previous["districts"])),
        "removed_districts": sorted(set(previous["districts"]) - set(following["districts"])),
    }
