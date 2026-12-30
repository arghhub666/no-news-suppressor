# Decision table and worked cases

Rules run top to bottom; the first match wins. Defaults:
duplicate threshold 0.92, similar threshold 0.75, staleness window 24 h,
merge window 4 h.

| # | Condition | Decision | Exit |
| --- | --- | --- | --- |
| 1 | No-change wording, history exists, not urgent | SILENT | 12 |
| 2 | No-change wording, no history | HOLD | 10 |
| 3 | Exact fingerprint in history, no material change, not urgent | SILENT | 12 |
| 4 | Similarity >= 0.92, no material change, not urgent | SILENT | 12 |
| 5 | Candidate age > staleness window, priority below high | HOLD | 10 |
| 6 | Similarity >= 0.75, no material change, priority below high | HOLD | 10 |
| 7 | Same topic/source within merge window, similarity >= 0.50, not urgent | MERGE | 11 |
| 8 | Low priority, no material change, history exists | HOLD | 10 |
| 9 | Otherwise | SEND | 0 |

## Why this order

- No-change wording is checked first because it is the sender admitting
  there is nothing to say. Even a low-similarity "all quiet" message is
  still an interruption about nothing.
- Exact and near duplicates come before staleness: a repeated old item
  is not "hold for digest" material, it is nothing.
- Staleness comes before similarity-hold so the reason names the real
  problem (age), which suggests refreshing rather than batching.
- MERGE sits after the suppression rules: a related update that is also
  a duplicate should vanish, not be appended. A related update with a
  material change skips the holds and lands here.
- Urgent overrides suppression and merge, but a stale urgent SEND still
  carries a note to say how old the news is.

## Worked cases

History: "Deploy finished: API is up, error rate 0.2%, queue depth 14."
sent 08:00, topic `deploys`; metrics report sent 09:00.

1. Same deploy text at 13:00 → rule 3, SILENT. Reformatting it
   (case, punctuation) still matches the fingerprint.
2. "No change since the morning report" at 13:00 → rule 1, SILENT.
3. "API is down, error rate 18%, queue depth 340." → new numbers and a
   new status word, so rules 3–6 cannot fire; rule 9, SEND.
4. Deploy update at 11:00, same topic, changed numbers → rules 3–6
   blocked by material change; rule 7, MERGE into the deploy thread.
   The same update marked urgent → SEND.
5. A snapshot describing two days ago at normal priority → rule 5,
   HOLD. At high priority → SEND with a staleness note.
6. A low-priority community mention with no numbers → rule 8, HOLD for
   the digest.
7. The very first report ever, empty history → rule 9, SEND. A first
   report that says "no change" → rule 2, HOLD: do not open a channel
   with nothing.

## Auditing silence

SILENT is a decision someone may later question ("why was I not told?").
Log the candidate text, fingerprint, decision and reasons for every
suppressed item. The `--json` output carries all of it. Silence you can
audit is a feature; silence you cannot explain is a bug waiting for a
bad day.
