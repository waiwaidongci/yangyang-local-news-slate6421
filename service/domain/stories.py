"""Persist draft versions, source signals and corrections for local news articles."""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime


KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
STATUSES = ("draft", "ready", "withdrawn")


def code(value, field):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError(f"{field} must be a lowercase identifier")
    return value


def count(value, field, low=0, high=1000000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{field} must be an integer between {low} and {high}")
    return value


def time(value, field):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(f"{field} must be a UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise ValueError(f"{field} is not a UTC timestamp") from error
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError(f"{field} must have second precision")
    return parsed


@dataclass(frozen=True)
class Story:
    story_id: str
    revision: int
    headline: str
    district: str
    category: str
    publisher: str
    cluster: str
    observed_at: str
    expires_at: str
    urgency: int
    confidence: int
    status: str
    correction_note: str

    @classmethod
    def parse(cls, data):
        headline = data.get("headline")
        if not isinstance(headline, str) or not 1 <= len(headline.strip()) <= 125:
            raise ValueError("headline must have 1 to 125 characters")
        status = data.get("status", "draft")
        if status not in STATUSES:
            raise ValueError("unrecognized story status")
        note = data.get("correction_note", "")
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError("correction_note must have at most 500 characters")
        observed = time(data.get("observed_at"), "observed_at")
        expires = time(data.get("expires_at"), "expires_at")
        if not 0 < (expires - observed).total_seconds() <= 14 * 86400:
            raise ValueError("story expiration must follow observation within 14 days")
        identifiers = [code(data.get(field), field) for field in ("district", "category", "publisher", "cluster")]
        return cls(code(data.get("story_id"), "story_id"), count(data.get("revision"), "revision", 1),
                   headline.strip(), *identifiers, data["observed_at"], data["expires_at"],
                   count(data.get("urgency"), "urgency", 0, 5),
                   count(data.get("confidence"), "confidence", 0, 100), status, note.strip())


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_story_revisions(
            story_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(story_id, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS news_live_stories(
            story_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, status TEXT NOT NULL,
            FOREIGN KEY(story_id, revision) REFERENCES news_story_revisions(story_id, revision)
        )
    """)


def get(db, data):
    story_id = code(data.get("story_id"), "story_id")
    revision = data.get("revision")
    if revision is None:
        row = db.execute("SELECT revision FROM news_live_stories WHERE story_id=?", (story_id,)).fetchone()
        revision = row["revision"] if row else None
    if revision is not None:
        count(revision, "revision", 1)
    row = db.execute("SELECT payload FROM news_story_revisions WHERE story_id=? AND revision=?",
                     (story_id, revision)).fetchone()
    if row is None:
        raise ValueError("unknown story revision")
    return json.loads(row["payload"])


def publish(db, data):
    story = Story.parse(data)
    result = asdict(story)
    row = db.execute("SELECT * FROM news_live_stories WHERE story_id=?", (story.story_id,)).fetchone()
    if row and story.revision == row["revision"]:
        if get(db, {"story_id": story.story_id}) != result:
            raise ValueError("story revision has a conflicting payload")
        return result
    if story.revision != (row["revision"] + 1 if row else 1):
        raise ValueError("story revision must advance by one")
    if row and row["status"] == "withdrawn" and story.status != "withdrawn" and not story.correction_note:
        raise ValueError("reinstatement requires a correction note")
    db.execute("INSERT INTO news_story_revisions VALUES(?, ?, ?)",
               (story.story_id, story.revision, json.dumps(result, ensure_ascii=False)))
    db.execute("""
        INSERT INTO news_live_stories VALUES(?, ?, ?)
        ON CONFLICT(story_id) DO UPDATE SET revision=excluded.revision, status=excluded.status
    """, (story.story_id, story.revision, story.status))
    return result


def current(db):
    rows = db.execute("""
        SELECT v.payload FROM news_live_stories live JOIN news_story_revisions v
        ON live.story_id=v.story_id AND live.revision=v.revision ORDER BY live.story_id
    """)
    return [Story(**json.loads(row["payload"])) for row in rows]


def history(db, data):
    story = get(db, {"story_id": data.get("story_id")})
    rows = db.execute("SELECT payload FROM news_story_revisions WHERE story_id=? ORDER BY revision",
                      (story["story_id"],))
    return {"story_id": story["story_id"], "latest_status": story["status"],
            "revisions": [json.loads(row["payload"]) for row in rows]}

def correction(db, data):
    before = get(db, {"story_id": data.get("story_id")})
    version = count(data.get("revision"), "revision", 2)
    note = data.get("correction_note")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("a correction note is required")
    if version not in (before["revision"], before["revision"] + 1):
        raise ValueError("correction revision does not match current draft")
    changes = {field: data[field] for field in ("headline", "status", "expires_at", "confidence") if field in data}
    if not changes:
        raise ValueError("specify a correction to headline, status, expiration or confidence")
    return publish(db, {**before, **changes, "revision": version, "correction_note": note})
