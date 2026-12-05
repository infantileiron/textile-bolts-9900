import math
import re


BOLT_ID = re.compile(r"BT-[0-9]{3,8}")
ATTRIBUTE_FIELDS = {"color", "weave", "width_cm", "length_m", "depot"}
MAX_SEQUENCE = 10 ** 12


def dimension(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError(f"{label} is outside the permitted dimensions")
    return value


def sequence(value, label):
    if type(value) is not int or not 1 <= value <= MAX_SEQUENCE:
        raise ValueError(f"{label} must be a positive source sequence")
    return value


def interval(start, end):
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440:
        raise ValueError("shift needs a half-open minute interval within one day")
    return start, end


def conflicts(holds, start, end):
    return [hold for hold in holds if hold["start"] < end and start < hold["end"]]


def visible_attributes(row, checkpoint):
    for revision in reversed(row["revisions"]):
        if revision["seq"] <= checkpoint:
            return revision
    return None


def normalized_attributes(payload):
    if not isinstance(payload, dict) or set(payload) != ATTRIBUTE_FIELDS:
        raise ValueError("a complete set of bolt attributes is required")
    applied = {}
    for field in ("color", "weave", "depot"):
        value = payload[field]
        if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", value):
            raise ValueError(f"invalid {field}")
        applied[field] = value
    applied["width_cm"] = dimension(payload["width_cm"], 25, 1000, "width_cm")
    applied["length_m"] = dimension(payload["length_m"], .5, 1000, "length_m")
    return applied


def valid_policy(policy):
    checkpoint = sequence(policy.get("checkpoint"), "checkpoint")
    depots = policy.get("depot_order")
    if (not isinstance(depots, list) or len(depots) > 30
            or any(not isinstance(depot, str) or not depot.strip() for depot in depots)
            or len(set(depots)) != len(depots)):
        raise ValueError("depot priorities must be a distinct short list")
    return checkpoint, depots
