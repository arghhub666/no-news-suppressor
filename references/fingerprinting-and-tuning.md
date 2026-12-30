# Fingerprinting, similarity and tuning

## Normalization

Before hashing or comparing, text is normalized:

1. Unicode NFKD decomposition, combining accents stripped.
2. Lowercased.
3. URLs removed.
4. ISO-8601 datetimes and clock times removed.
5. Decimal points/commas kept only between digits, so `0.2%` survives
   while sentence punctuation is dropped.
6. Remaining punctuation removed, whitespace collapsed.

Numbers are kept deliberately. In status reporting, the number usually
is the news: a changed count, price, score or rate must change the
fingerprint and count as a material change. Timestamps and URLs are
removed deliberately too: they change on every resend and would
otherwise disguise duplicates.

The fingerprint is the first 16 hex characters of the SHA-256 of the
normalized text. Sixteen hex characters (64 bits) is plenty for
deduplicating a message history; it is not a security primitive and
should not be used as one.

## Similarity

Similarity is the stronger of two cheap signals:

- `difflib` sequence ratio over the normalized strings, and
- token Jaccard overlap (shared words over total distinct words).

Taking the maximum makes the measure forgiving of reordering (Jaccard)
and of small edits in long templates (sequence ratio). The cost: it is
still text overlap, not meaning. A paraphrase of the same fact can score
below the similar threshold and SEND; two different facts poured into
the same template can score above it and be held, unless their numbers
or status words differ, which is exactly what material-change detection
checks.

## Material change markers

- **New numbers**: numeric tokens in the candidate that the closest
  history item does not contain.
- **New status words**: words from a fixed English list (up, down,
  resolved, failed, recovered, delayed, approved, ...) appearing in the
  candidate but not in the closest history item.

Either one blocks the duplicate/similar suppression rules. Neither is
proof the news matters — a queue depth moving 14 → 15 is a material
change by this measure. If small numeric wobble is noise in your
channel, round numbers in the candidate text before evaluating, or
route those reports at low priority so they batch into digests.

## Tuning

Change one knob at a time, then replay a week of real candidates
through `evaluate` in order, appending SENDs to a scratch history, and
read the reasons before trusting the new setting.

| Symptom | Knob |
| --- | --- |
| Paraphrased repeats get through | Lower `--similar-threshold` (e.g. 0.75 → 0.65) so more lands in HOLD |
| Distinct template reports get held | Raise `--duplicate-threshold` toward 0.97 and `--similar-threshold` toward 0.85 |
| Updates ping separately all morning | Widen `--merge-window-hours` and make sure topic/source labels match |
| Digest contains ancient items | Shorten `--stale-hours` so old candidates are held earlier and refreshed or dropped |
| Everything is urgent, nothing suppressed | That is a policy problem, not a threshold problem. Reserve urgent for genuine interrupts |

## History hygiene

- Append only messages that actually went out, with the text as sent.
- Keep topic/source labels stable; MERGE depends on exact matches.
- Prune history older than your longest window if it grows large, but
  keep at least the staleness and merge windows covered. Duplicate
  detection only sees what history still holds: a repeat of a pruned
  message looks novel.
- Store held items separately from history. Held is not sent; mixing
  them suppresses news nobody received.
