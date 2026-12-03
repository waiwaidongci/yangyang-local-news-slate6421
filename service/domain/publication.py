"""Freeze editor-approved editions while suppressing stale or withdrawn live slots."""

import json

from . import ranking, rules, selection, stories
from .stories import code, count


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_editions(
            edition TEXT NOT NULL,
            version INTEGER NOT NULL,
            rule_revision INTEGER NOT NULL,
            published_at TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY(edition, version),
            FOREIGN KEY(edition, rule_revision) REFERENCES news_rules(edition, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_current_editions(
            edition TEXT PRIMARY KEY,
            version INTEGER NOT NULL,
            FOREIGN KEY(edition, version) REFERENCES news_editions(edition, version)
        )
    """)


def latest(db, edition):
    return db.execute("SELECT version FROM news_current_editions WHERE edition=?", (edition,)).fetchone()


def stored(db, edition, version):
    row = db.execute("SELECT payload FROM news_editions WHERE edition=? AND version=?", (edition, version)).fetchone()
    if not row:
        raise ValueError("unknown published edition")
    return json.loads(row["payload"])


def publish(db, data):
    edition = code(data.get("edition"), "edition")
    version = count(data.get("version"), "version", 1)
    held = count(data.get("expected_rule_revision"), "expected_rule_revision", 1)
    latest_row = latest(db, edition)
    current = latest_row["version"] if latest_row else 0
    if current == version:
        published = stored(db, edition, version)
        if published["rule_revision"] != held or published["as_of"] != data.get("as_of"):
            raise ValueError("conflicting replay of published edition")
        return published
    if version != current + 1:
        raise ValueError("publication version must follow the prior version")
    when = stories.time(data.get("as_of"), "as_of")
    if current and when < stories.time(stored(db, edition, current)["as_of"], "published_at"):
        raise ValueError("edition publication cannot move backward in time")
    result = selection.preview(db, data)
    if result["rule_revision"] != held:
        raise ValueError("editorial rule changed before publication")
    if not result["selection"]["district_floor_met"]:
        raise ValueError("district floor cannot be met with current candidates")
    published = {**result, "version": version}
    db.execute("INSERT INTO news_editions VALUES(?, ?, ?, ?, ?)",
               (edition, version, held, data["as_of"], json.dumps(published, ensure_ascii=False)))
    db.execute("""
        INSERT INTO news_current_editions VALUES(?, ?)
        ON CONFLICT(edition) DO UPDATE SET version=excluded.version
    """, (edition, version))
    return published


def history(db, data):
    edition = code(data.get("edition"), "edition")
    rows = db.execute("""
        SELECT version,rule_revision,published_at FROM news_editions
        WHERE edition=? ORDER BY version
    """, (edition,))
    descriptors = [dict(row) for row in rows]
    return {"edition": edition, "versions": descriptors,
            "current_version": descriptors[-1]["version"] if descriptors else None}


def archive(db, data):
    edition = code(data.get("edition"), "edition")
    version = count(data.get("version"), "version", 1)
    return stored(db, edition, version)


def live_feed(db, data):
    edition = code(data.get("edition"), "edition")
    when = stories.time(data.get("as_of"), "as_of")
    active = latest(db, edition)
    if not active:
        return {"edition": edition, "version": None, "items": [], "removed": []}
    record = stored(db, edition, active["version"])
    if when < stories.time(record["as_of"], "published_at"):
        raise ValueError("as_of precedes the current edition publication")
    rule = rules.get(db, {"edition": edition})
    surviving, removed = [], []
    for item in record["items"]:
        current = stories.Story(**stories.get(db, {"story_id": item["story_id"]}))
        reason = ranking.eligibility(current, rule, when)
        if not reason and current.revision != item["revision"]:
            reason = "revision-changed"
        if reason:
            removed.append({"story_id": current.story_id, "reason": reason})
        else:
            surviving.append(item)
    if rule.revision != record["rule_revision"]:
        reranked = [(stories.Story(**stories.get(db, {"story_id": item["story_id"]})), item)
                    for item in surviving]
        state = selection.Slate(rule)
        surviving = []
        for story, item in reranked:
            candidate = ranking.score(story, rule, when)
            reason = state.rejection(candidate) or ("slots-full" if state.full() else None)
            if reason:
                removed.append({"story_id": story.story_id, "reason": reason})
            else:
                state.add(candidate)
                surviving.append(item)
    return {"edition": edition, "version": record["version"], "rule_revision": rule.revision,
            "items": surviving, "removed": removed,
            "republish_recommended": bool(removed) or rule.revision != record["rule_revision"]}


def slot_diff(db, data):
    edition = code(data.get("edition"), "edition")
    older = count(data.get("from_version"), "from_version", 1)
    later = count(data.get("to_version"), "to_version", older)
    previous = {row["story_id"]: row for row in stored(db, edition, older)["items"]}
    current = {row["story_id"]: row for row in stored(db, edition, later)["items"]}
    changed = [story_id for story_id in previous.keys() & current.keys()
               if any(previous[story_id][name] != current[story_id][name] for name in ("revision", "slot"))]
    return {"edition": edition, "from_version": older, "to_version": later,
            "added_ids": sorted(current.keys() - previous.keys()),
            "removed_ids": sorted(previous.keys() - current.keys()), "changed_slot_or_revision": sorted(changed)}

def latest_delivery(db, data):
    """Report active slots and gaps for the delivery service."""
    feed = live_feed(db, data)
    rule = rules.get(db, {"edition": feed["edition"]})
    available_districts = {entry["district"] for entry in feed["items"]}
    return {
        "edition": feed["edition"],
        "version": feed["version"],
        "rule_revision": rule.revision,
        "occupied_slots": [entry["slot"] for entry in feed["items"]],
        "clean_slots": len(feed["items"]),
        "planned_slots": rule.slots,
        "can_meet_current_district_floor": len(available_districts) >= rule.min_districts,
        "suppressed_story_ids": [entry["story_id"] for entry in feed["removed"]],
        "missing_districts": sorted(set(rule.districts) - available_districts),
        "refresh_needed": feed.get("republish_recommended", True),
    }
