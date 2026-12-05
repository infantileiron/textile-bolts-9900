import re

from .availability import conflicts, dimension, interval, valid_policy, visible_attributes


def rank(query, records, policy, context):
    """Return every eligible bolt under the policy, fully ordered without the query limit.

    Trial replays use this complete ordering so a bolt beyond the response page still receives a
    concrete rank, and a bolt that drops out can be placed after every remaining hit.
    """
    start, end = interval(query.get("start"), query.get("end"))
    width = dimension(query.get("width_cm"), 25, 1000, "width_cm")
    length = dimension(query.get("length_m"), .5, 1000, "length_m")
    text = query.get("text", "")
    if not isinstance(text, str) or len(text) > 120:
        raise ValueError("text must be at most 120 characters")
    wanted = re.findall(r"[a-z0-9-]+", text.lower())
    if text.strip() and not wanted:
        raise ValueError("text must name a color, weave or depot")
    checkpoint, depots = valid_policy(policy)
    ranked = []
    for row in records:
        if row["status"] == "withdrawn" or conflicts(row["holds"], start, end):
            continue
        view = visible_attributes(row, checkpoint)
        if view is None:
            continue
        latest = row["revisions"][-1]
        # Physical dimensions can shrink after a check-in correction. Historical index reads still
        # honor the currently confirmed dimensions before creating a new pickup commitment.
        physical_width = min(view["width_cm"], latest["width_cm"])
        physical_length = min(view["length_m"], latest["length_m"])
        labels = {view["color"], view["weave"], view["depot"], row["id"].lower()}
        if physical_width < width or physical_length < length or any(term not in labels for term in wanted):
            continue
        depot_rank = depots.index(latest["depot"]) if latest["depot"] in depots else len(depots)
        item = {"id": row["id"], "pick_up_at": latest["depot"], "indexed_depot": view["depot"],
                "width_cm": physical_width, "length_m": physical_length, "color": view["color"],
                "weave": view["weave"], "indexed_seq": view["seq"], "confirmed_seq": row["source_seq"],
                "start": start, "end": end, "surplus_m": round(physical_length - length, 3)}
        ranked.append(((depot_rank, item["surplus_m"], physical_width - width, row["id"]), item))
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked]


def evaluate(query, records, policy, context):
    limit = query.get("limit", 8)
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("limit must be a 1–25 integer")
    ordered = rank(query, records, policy, context)
    checkpoint, _ = valid_policy(policy)
    return {"items": ordered[:limit],
            "metadata": {"checkpoint": checkpoint, "eligible_count": len(ordered)}}
