#!/usr/bin/env python3
"""No-News Suppressor: decide SEND / HOLD / MERGE / SILENT before pinging.

Standard library only. No network. Reads only files you point it at,
writes nothing.

The honest premise: for status monitors, news digests, inbox watchers and
scheduled agent reports, success often means nothing is sent. A repeated
"still the same" message trains people to ignore the channel, so the one
message that matters gets missed too. This tool compares a candidate
message against a history of what was already sent and recommends one of
four actions, with reasons you can audit.

It does not monitor anything by itself. Without a scheduler (cron, a task
runner, your agent's own loop) calling it, nothing runs and nothing is
suppressed. It also does not send messages; it only decides.
"""
import argparse
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

EXIT_SEND = 0
EXIT_BAD_INPUT = 2
EXIT_HOLD = 10
EXIT_MERGE = 11
EXIT_SILENT = 12
DECISION_EXIT = {"SEND": EXIT_SEND, "HOLD": EXIT_HOLD,
                 "MERGE": EXIT_MERGE, "SILENT": EXIT_SILENT}

NO_CHANGE_PHRASES = [
    "no change", "no changes", "unchanged", "still the same",
    "still same", "nothing new", "no news", "no updates", "no update",
    "as before", "same as before", "status quo", "no movement",
    "nothing to report", "all quiet", "still pending", "still waiting",
    "no difference", "identical to", "remains the same",
]
STATUS_WORDS = {
    "up", "down", "open", "closed", "pass", "passed", "fail", "failed",
    "error", "errors", "resolved", "broken", "fixed", "online", "offline",
    "available", "unavailable", "increased", "decreased", "rose", "fell",
    "new", "changed", "released", "launched", "cancelled", "canceled",
    "delayed", "approved", "rejected", "live", "dead", "warning",
    "critical", "recovered", "started", "stopped", "completed",
}
# Volatile decoration that should not make a duplicate look new.
_URL = re.compile(r"https?://\S+|www\.\S+")
_ISO_DT = re.compile(r"\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}(:\d{2})?(z|[+-]\d{2}:?\d{2})?")
_TIME = re.compile(r"\b\d{1,2}:\d{2}(:\d{2})?\s*(am|pm)?\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?%?")


class BadInput(Exception):
    pass


def normalize(text):
    """Lowercase, strip accents/URLs/timestamps/punctuation, collapse space.

    Numbers are kept on purpose: a price, count or score changing is
    exactly the kind of change that should break suppression.
    """
    if not isinstance(text, str):
        raise BadInput("text must be a string")
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.lower()
    t = _URL.sub(" ", t)
    t = _ISO_DT.sub(" ", t)
    t = _TIME.sub(" ", t)
    # Keep a decimal point/comma only between digits (0.2% survives,
    # sentence punctuation does not glue itself to words).
    t = re.sub(r"(?<!\d)[.,]|[.,](?!\d)", " ", t)
    t = re.sub(r"[^a-z0-9%., ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def fingerprint(text):
    norm = normalize(text)
    if not norm:
        raise BadInput("text is empty after normalization")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def similarity(a_norm, b_norm):
    """Blend sequence ratio and token Jaccard; return the stronger signal."""
    if not a_norm or not b_norm:
        return 0.0
    seq = difflib.SequenceMatcher(None, a_norm, b_norm).ratio()
    ta, tb = set(a_norm.split()), set(b_norm.split())
    jac = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
    return round(max(seq, jac), 4)


def numbers_in(norm):
    return sorted(_NUMBER.findall(norm))


def status_words_in(norm):
    return sorted(set(norm.split()) & STATUS_WORDS)


def no_change_hits(norm):
    return [p for p in NO_CHANGE_PHRASES if p in norm]


def parse_time(value, field):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise BadInput("%s must be an ISO-8601 string" % field)
    raw = value.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise BadInput("%s is not a valid ISO-8601 timestamp: %r" % (field, value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load_json_list(path, keys, label):
    p = Path(path)
    if not p.is_file():
        raise BadInput("%s file not found: %s" % (label, path))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise BadInput("cannot read %s file %s: %s" % (label, path, exc))
    except json.JSONDecodeError as exc:
        raise BadInput("%s file is not valid JSON: %s" % (label, exc))
    if isinstance(data, dict):
        for key in keys:
            if key in data:
                data = data[key]
                break
        else:
            raise BadInput("%s JSON object must contain one of: %s"
                           % (label, ", ".join(keys)))
    if not isinstance(data, list):
        raise BadInput("%s JSON must be a list of objects" % label)
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise BadInput("%s item %d must be an object" % (label, i))
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            raise BadInput("%s item %d needs a non-empty 'text' string" % (label, i))
    return data


def item_time(item, index, label):
    for key in ("sent_at", "held_at", "timestamp", "at", "time"):
        if item.get(key) is not None:
            return parse_time(item[key], "%s item %d '%s'" % (label, index, key))
    return None


def evaluate(candidate, history, now, candidate_at=None, topic=None,
             source=None, priority="normal", stale_hours=24.0,
             duplicate_threshold=0.92, similar_threshold=0.75,
             merge_window_hours=4.0):
    if priority not in ("low", "normal", "high", "urgent"):
        raise BadInput("priority must be low, normal, high or urgent")
    for name, val in (("duplicate-threshold", duplicate_threshold),
                      ("similar-threshold", similar_threshold)):
        if not 0.0 <= val <= 1.0:
            raise BadInput("%s must be between 0 and 1" % name)
    if similar_threshold > duplicate_threshold:
        raise BadInput("similar-threshold must not exceed duplicate-threshold")
    if stale_hours < 0 or merge_window_hours < 0:
        raise BadInput("stale-hours and merge-window-hours must be >= 0")

    norm = normalize(candidate)
    if not norm:
        raise BadInput("candidate text is empty after normalization")
    fp = fingerprint(candidate)
    reasons = []
    age_hours = None
    if candidate_at is not None:
        age_hours = round((now - candidate_at).total_seconds() / 3600.0, 3)
        if age_hours < 0:
            reasons.append("candidate timestamp is in the future; age treated as 0")
            age_hours = 0.0

    scored = []
    for i, item in enumerate(history):
        inorm = normalize(item["text"])
        if not inorm:
            continue
        when = item_time(item, i, "history")
        scored.append({
            "index": i,
            "text": item["text"],
            "fingerprint": fingerprint(item["text"]),
            "similarity": similarity(norm, inorm),
            "sent_at": when.isoformat() if when else None,
            "age_hours": (round((now - when).total_seconds() / 3600.0, 3)
                          if when else None),
            "topic": item.get("topic"),
            "source": item.get("source"),
            "_norm": inorm,
        })
    scored.sort(key=lambda s: s["similarity"], reverse=True)
    closest = scored[0] if scored else None
    exact = [s for s in scored if s["fingerprint"] == fp]

    cand_numbers = numbers_in(norm)
    cand_status = status_words_in(norm)
    new_numbers, new_status = [], []
    if closest:
        new_numbers = sorted(set(cand_numbers) - set(numbers_in(closest["_norm"])))
        new_status = sorted(set(cand_status) - set(status_words_in(closest["_norm"])))
    material_change = bool(new_numbers or new_status)
    hits = no_change_hits(norm)
    same_thread = bool(closest and (
        (topic and closest["topic"] == topic) or
        (source and closest["source"] == source)))
    recent_thread = bool(same_thread and closest["age_hours"] is not None
                         and 0 <= closest["age_hours"] <= merge_window_hours)
    stale = bool(age_hours is not None and age_hours > stale_hours)

    # Decision table, in order. See references/decision-table.md.
    if hits and priority != "urgent":
        if history:
            decision = "SILENT"
            reasons.append("explicit no-change wording (%s) after %d prior "
                           "message(s); sending it teaches readers to ignore "
                           "the channel" % (", ".join(hits), len(history)))
        else:
            decision = "HOLD"
            reasons.append("explicit no-change wording (%s) with no prior "
                           "report; hold it for a digest instead of opening "
                           "with nothing" % ", ".join(hits))
    elif exact and not material_change and priority != "urgent":
        decision = "SILENT"
        reasons.append("exact duplicate fingerprint %s already sent "
                       "(history item %d)" % (fp, exact[0]["index"]))
    elif (closest and closest["similarity"] >= duplicate_threshold
          and not material_change and priority != "urgent"):
        decision = "SILENT"
        reasons.append("near-duplicate of history item %d (similarity %.2f "
                       ">= %.2f) with no new numbers or status words"
                       % (closest["index"], closest["similarity"],
                          duplicate_threshold))
    elif stale and priority not in ("high", "urgent"):
        decision = "HOLD"
        reasons.append("candidate is %.1f h old, beyond the %.1f h staleness "
                       "window; hold for a digest or refresh it first"
                       % (age_hours, stale_hours))
    elif (closest and closest["similarity"] >= similar_threshold
          and not material_change and priority not in ("high", "urgent")):
        decision = "HOLD"
        reasons.append("similar to history item %d (similarity %.2f) with "
                       "no material change markers; hold for a digest"
                       % (closest["index"], closest["similarity"]))
    elif recent_thread and closest["similarity"] >= 0.5 and priority != "urgent":
        decision = "MERGE"
        reasons.append("related update to a %s sent %.1f h ago (similarity "
                       "%.2f); append it to that thread/digest instead of "
                       "a separate ping"
                       % ("topic" if topic and closest["topic"] == topic else "source",
                          closest["age_hours"], closest["similarity"]))
    elif priority == "low" and not material_change and history:
        decision = "HOLD"
        reasons.append("low priority with no material change markers; "
                       "batch it into the next digest")
    else:
        decision = "SEND"
        if not history:
            reasons.append("no history to duplicate; first report goes out")
        elif material_change:
            bits = []
            if new_numbers:
                bits.append("new numbers: " + ", ".join(new_numbers))
            if new_status:
                bits.append("new status words: " + ", ".join(new_status))
            reasons.append("material change vs closest history item %d (%s)"
                           % (closest["index"], "; ".join(bits)))
        elif priority in ("high", "urgent"):
            reasons.append("%s priority overrides suppression" % priority)
        else:
            reasons.append("novel enough vs history (closest similarity %.2f)"
                           % (closest["similarity"] if closest else 0.0))
    if stale and decision == "SEND":
        reasons.append("note: candidate is stale (%.1f h) but priority/change "
                       "justified sending; say how old it is" % age_hours)

    public_closest = None
    if closest:
        public_closest = {k: v for k, v in closest.items() if not k.startswith("_")}
    return {
        "decision": decision,
        "exit_code": DECISION_EXIT[decision],
        "fingerprint": fp,
        "normalized": norm,
        "reasons": reasons,
        "closest_history": public_closest,
        "history_size": len(history),
        "candidate_age_hours": age_hours,
        "stale": stale,
        "material_change": material_change,
        "new_numbers": new_numbers,
        "new_status_words": new_status,
        "no_change_phrases": hits,
        "priority": priority,
        "thresholds": {"duplicate": duplicate_threshold,
                       "similar": similar_threshold,
                       "stale_hours": stale_hours,
                       "merge_window_hours": merge_window_hours},
    }


def build_digest(held, title="Digest"):
    seen = {}
    duplicates = 0
    for i, item in enumerate(held):
        fp = fingerprint(item["text"])
        if fp in seen:
            duplicates += 1
            continue
        group = item.get("topic") or item.get("source") or "General"
        if not isinstance(group, str) or not group.strip():
            raise BadInput("held item %d topic/source must be a string" % i)
        seen[fp] = {"text": item["text"].strip(), "group": group.strip(),
                    "fingerprint": fp,
                    "held_at": item.get("held_at") or item.get("timestamp")}
    groups = {}
    for entry in seen.values():
        groups.setdefault(entry["group"], []).append(entry)
    lines = ["# %s" % title, ""]
    if not seen:
        lines.append("Nothing to send. No held items survived deduplication.")
        decision = "SILENT"
    else:
        decision = "SEND"
        for group in sorted(groups):
            lines.append("## %s" % group)
            for entry in groups[group]:
                lines.append("- %s" % " ".join(entry["text"].split()))
            lines.append("")
        if duplicates:
            lines.append("(%d duplicate held item(s) suppressed.)" % duplicates)
    return {"decision": decision, "exit_code": DECISION_EXIT[decision],
            "title": title, "item_count": len(seen),
            "duplicates_suppressed": duplicates,
            "groups": {g: [e["text"] for e in v] for g, v in sorted(groups.items())},
            "markdown": "\n".join(lines).rstrip() + "\n"}


def read_candidate(args):
    if args.text and args.text_file:
        raise BadInput("use only one of --text and --text-file")
    if args.text_file:
        p = Path(args.text_file)
        if not p.is_file():
            raise BadInput("text file not found: %s" % args.text_file)
        text = p.read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        raise BadInput("provide --text or --text-file")
    if not text.strip():
        raise BadInput("candidate text is empty")
    return text


def emit(payload, as_json, human_lines):
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for line in human_lines:
            print(line)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="no_news.py",
        description="Decide SEND/HOLD/MERGE/SILENT for a candidate message "
                    "against sent-history. Exit codes: 0 SEND, 10 HOLD, "
                    "11 MERGE, 12 SILENT, 2 bad input.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_fp = sub.add_parser("fingerprint", help="normalized-text fingerprint")
    p_fp.add_argument("--text")
    p_fp.add_argument("--text-file")
    p_fp.add_argument("--json", action="store_true")

    p_ev = sub.add_parser("evaluate", help="decide on a candidate message")
    p_ev.add_argument("--text")
    p_ev.add_argument("--text-file")
    p_ev.add_argument("--history", required=True,
                      help="JSON list (or {\"messages\": [...]}) of sent items")
    p_ev.add_argument("--now", help="ISO-8601 'now' for reproducible runs")
    p_ev.add_argument("--candidate-at", help="ISO-8601 time the candidate describes")
    p_ev.add_argument("--topic")
    p_ev.add_argument("--source")
    p_ev.add_argument("--priority", default="normal",
                      choices=["low", "normal", "high", "urgent"])
    p_ev.add_argument("--stale-hours", type=float, default=24.0)
    p_ev.add_argument("--duplicate-threshold", type=float, default=0.92)
    p_ev.add_argument("--similar-threshold", type=float, default=0.75)
    p_ev.add_argument("--merge-window-hours", type=float, default=4.0)
    p_ev.add_argument("--json", action="store_true")

    p_dg = sub.add_parser("digest", help="merge held items into one digest")
    p_dg.add_argument("--held", required=True,
                      help="JSON list (or {\"held\": [...]}) of held items")
    p_dg.add_argument("--title", default="Digest")
    p_dg.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "fingerprint":
            text = read_candidate(args)
            payload = {"fingerprint": fingerprint(text),
                       "normalized": normalize(text)}
            emit(payload, args.json,
                 ["fingerprint: %s" % payload["fingerprint"],
                  "normalized:  %s" % payload["normalized"]])
            return 0
        if args.command == "evaluate":
            text = read_candidate(args)
            history = load_json_list(args.history, ("messages", "history"), "history")
            now = parse_time(args.now, "--now") if args.now else datetime.now(timezone.utc)
            cand_at = parse_time(args.candidate_at, "--candidate-at") if args.candidate_at else None
            result = evaluate(text, history, now, candidate_at=cand_at,
                              topic=args.topic, source=args.source,
                              priority=args.priority,
                              stale_hours=args.stale_hours,
                              duplicate_threshold=args.duplicate_threshold,
                              similar_threshold=args.similar_threshold,
                              merge_window_hours=args.merge_window_hours)
            human = ["decision: %s" % result["decision"],
                     "fingerprint: %s" % result["fingerprint"]]
            human += ["reason: %s" % r for r in result["reasons"]]
            if result["closest_history"]:
                c = result["closest_history"]
                human.append("closest history item %d, similarity %.2f"
                             % (c["index"], c["similarity"]))
            emit(result, args.json, human)
            return result["exit_code"]
        if args.command == "digest":
            held = load_json_list(args.held, ("held", "items"), "held")
            result = build_digest(held, title=args.title)
            emit(result, args.json, [result["markdown"].rstrip()])
            return result["exit_code"]
    except BadInput as exc:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc), "exit_code": EXIT_BAD_INPUT}))
        else:
            print("error: %s" % exc, file=sys.stderr)
        return EXIT_BAD_INPUT
    return EXIT_BAD_INPUT


if __name__ == "__main__":
    sys.exit(main())
