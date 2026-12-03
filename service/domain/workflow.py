"""Service entry points for the local newsroom."""

from . import publication, ranking, rules, selection, stories


def configure(db):
    stories.configure(db)
    rules.configure(db)
    publication.configure(db)


ACTIONS = {
    "publish-story": stories.publish,
    "correct-story": stories.correction,
    "get-story": stories.get,
    "story-history": stories.history,
    "publish-edition-rule": rules.publish,
    "edition-rule-diff": rules.diff,
    "get-edition-rule": rules.read,
    "edition-rule-history": rules.history,
    "rank-stories": ranking.report,
    "cluster-candidates": ranking.cluster_candidates,
    "explain-story": ranking.explain,
    "district-candidates": ranking.district_candidates,
    "freshness-bands": ranking.freshness_bands,
    "preview-slate": selection.preview,
    "slate-suppressed": selection.suppressed,
    "slate-coverage": selection.coverage,
    "publish-slate": publication.publish,
    "live-feed": publication.live_feed,
    "delivery-status": publication.latest_delivery,
    "edition-history": publication.history,
    "archived-slate": publication.archive,
    "published-slot-diff": publication.slot_diff,
}
