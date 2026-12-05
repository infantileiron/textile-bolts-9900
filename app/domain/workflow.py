from .availability import BOLT_ID, conflicts, interval, normalized_attributes, sequence, valid_policy
from .engine import evaluate


def index_event(payload, records):
    identity, op = payload.get("id"), payload.get("op")
    if not isinstance(identity, str) or not BOLT_ID.fullmatch(identity) or op not in ("upsert", "withdraw"):
        raise ValueError("event requires a bolt ID and known operation")
    received = sequence(payload.get("seq"), "seq")
    attributes = normalized_attributes(payload.get("attributes")) if op == "upsert" else None
    row = next((value for value in records if value["id"] == identity), None)
    if row and row["status"] == "withdrawn":
        return {"response": {"id": identity, "status": "ignored", "reason": "permanent_tombstone"}}
    if row and received == row["source_seq"]:
        old_data = {field: row["revisions"][-1][field] for field in attributes} if attributes is not None else None
        if old_data != attributes or op == "withdraw":
            raise ValueError("conflicting event for same producer sequence")
        return {"response": {"id": identity, "status": "ignored", "reason": "duplicate_sequence"}}
    if row and received < row["source_seq"]:
        return {"response": {"id": identity, "status": "ignored", "reason": "stale_sequence"}}
    history = list(row["revisions"]) if row else []
    if op == "upsert":
        history.append({"seq": received, **attributes})
    change = {"id": identity, "source_seq": received, "status": "withdrawn" if op == "withdraw" else "active",
              "revisions": history, "holds": list(row["holds"]) if row else []}
    return {"changes": [change], "response": {"id": identity, "status": change["status"], "seq": received}}


def ticket_change(command, payload, row, records, policy, context):
    ticket = payload.get("ticket")
    if not isinstance(ticket, str) or not 1 <= len(ticket.strip()) <= 40:
        raise ValueError("ticket is required")
    holds = list(row["holds"])
    existing = next((hold for hold in holds if hold["ticket"] == ticket), None)
    if command == "reserve_bolt":
        start, end = interval(payload.get("start"), payload.get("end"))
        intended = {"ticket": ticket, "start": start, "end": end}
        if existing == intended and row["status"] == "active":
            return {"response": {"id": row["id"], "ticket": ticket, "status": "already_held"}}
        if existing or conflicts(holds, start, end):
            raise ValueError("bolt already held for requested shift")
        query = {"text": row["id"], "width_cm": payload.get("width_cm"), "length_m": payload.get("length_m"),
                 "start": start, "end": end}
        if not evaluate(query, [row], policy, context)["items"]:
            raise ValueError("bolt is not currently suitable and available")
        holds.append(intended)
        state = "held"
    else:
        if existing is None:
            raise ValueError("unknown hold ticket")
        holds.remove(existing)
        state = "released"
    return {"changes": [{**row, "holds": holds}], "response": {"id": row["id"], "ticket": ticket, "status": state}}


def apply(command, payload, records, policy, context):
    if command == "index_event":
        return index_event(payload, records)
    if command == "set_checkpoint":
        updated = {**policy, "checkpoint": payload.get("checkpoint")}
        checkpoint, _ = valid_policy(updated)
        if checkpoint > max((row["source_seq"] for row in records), default=0):
            raise ValueError("checkpoint cannot exceed received source sequence")
        return {"policy": updated, "response": {"before": policy["checkpoint"], "checkpoint": checkpoint}}
    if command not in ("reserve_bolt", "release_bolt"):
        raise ValueError("unsupported bolt command")
    row = next((value for value in records if value["id"] == payload.get("id")), None)
    if row is None:
        raise ValueError("unknown bolt")
    return ticket_change(command, payload, row, records, policy, context)
