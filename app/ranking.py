"""Shadow trial ranking for ordering changes.

Before a new find-bolt ordering is published, every real observed search is replayed against both
the ordering the crew actually used (the policy of the release exposed to that search) and the
candidate ordering, on the snapshot that was live when the search happened. Receipts naming the
bolt that was physically taken are then compared per pick-up depot: a depot where more taken bolts
move down than move up vetoes the new ordering.
"""

from app import policies, releases
from app.domain.engine import rank
from app.errors import BusinessError
from app.jsoncodec import digest, dump, load

# A "selected" receipt is the crew confirming which bolt they walked away with. Open/rejected
# signals are browsing or refusal, not a pickup, so they do not enter the trial.
PICKUP_EVENTS = frozenset({"selected"})


def _rank_map(query, rows, policy):
    items = rank(query, [body for _, _, body in rows], policy, {})
    return items, {item["id"]: index + 1 for index, item in enumerate(items)}


def _position(position_of, items, item_id):
    # A bolt absent from the hits counts as placed after every remaining hit.
    return position_of.get(item_id, len(items) + 1)


def _pickup_depot(item_id, old_items, new_items, rows):
    for items in (old_items, new_items):
        for item in items:
            if item["id"] == item_id:
                return item["pick_up_at"]
    for _, _, body in rows:
        if body.get("id") == item_id and body.get("revisions"):
            return body["revisions"][-1]["depot"]
    return "unknown"


def depot_summary(instances):
    summary = {}
    for instance in instances:
        depot = summary.setdefault(instance["depot"],
                                   {"depot": instance["depot"], "promoted": 0, "demoted": 0, "unchanged": 0})
        depot[instance["movement"]] += 1
    return [summary[name] for name in sorted(summary)]


def build_report(db, candidate_policy):
    impressions = db.execute("SELECT * FROM impressions ORDER BY id").fetchall()
    snapshots, snapshot_policies = {}, {}
    instances = []
    skipped_searches = 0

    def snapshot_for(generation):
        if generation not in snapshots:
            release = releases.get_release(db, generation)
            snapshots[generation] = releases.checked_snapshot(db, release)
            snapshot_policies[generation] = policies.get(db, release["revision"])
        return snapshots[generation], snapshot_policies[generation]

    for impression in impressions:
        generation = impression["generation"]
        receipts = db.execute(
            "SELECT DISTINCT item,event FROM responses WHERE impression=? AND event IN ({}) ORDER BY item".format(
                ",".join("?" for _ in PICKUP_EVENTS)),
            (impression["id"], *sorted(PICKUP_EVENTS))).fetchall()
        if not receipts:
            continue
        try:
            query = load(impression["query"])
            old_rows, old_policy = snapshot_for(generation)
            old_items, old_positions = _rank_map(query, old_rows, old_policy)
            new_items, new_positions = _rank_map(query, old_rows, candidate_policy)
        except (ValueError, TypeError, KeyError, BusinessError):
            # Legacy impressions without a replayable query cannot participate; they must not be
            # allowed to silently invent a verdict.
            skipped_searches += 1
            continue
        for receipt in receipts:
            item_id = receipt["item"]
            old_rank = _position(old_positions, old_items, item_id)
            new_rank = _position(new_positions, new_items, item_id)
            if new_rank < old_rank:
                movement = "promoted"
            elif new_rank > old_rank:
                movement = "demoted"
            else:
                movement = "unchanged"
            instances.append({
                "impression_id": impression["id"], "item_id": item_id,
                "depot": _pickup_depot(item_id, old_items, new_items, old_rows),
                "old_rank": old_rank, "new_rank": new_rank, "movement": movement,
            })

    depots = depot_summary(instances)
    blocking = [row["depot"] for row in depots if row["demoted"] > row["promoted"]]
    report = {
        "admissible": not blocking,
        "observed_searches": len(impressions),
        "replayable_searches": len(impressions) - skipped_searches,
        "skipped_searches": skipped_searches,
        "pickups": len(instances),
        "depots": depots,
        "blocking_depots": blocking,
        "instances": instances,
        "trial_checksum": digest(instances),
    }
    return report


def save(db, generation, report):
    db.execute("INSERT INTO ranking_trials(generation,report) VALUES (?,?)", (generation, dump(report)))


def fetch(db, generation):
    row = db.execute("SELECT report FROM ranking_trials WHERE generation=?", (generation,)).fetchone()
    return load(row["report"]) if row is not None else None
