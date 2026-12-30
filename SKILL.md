---
name: no-news-suppressor
description: Send-or-stay-silent decision engine for status monitors, news digests, inbox watchers and scheduled agent reports. Before sending a candidate message, compare it with a JSON history of what was already sent: normalized-text fingerprinting catches exact and reformatted duplicates, similarity ratio plus change markers (new numbers, new status words) catch near-duplicates, a staleness window holds old news, and explicit no-change wording is suppressed. Returns SEND, HOLD, MERGE or SILENT with auditable reasons and branchable exit codes, and merges held items into one deduplicated digest. Use when a recurring report keeps pinging people with duplicates, "still the same" updates, or stale items. Success often means nothing is sent. It decides only; it does not send, and without a scheduler calling it, nothing is monitored.
---

# No-News Suppressor

A recurring report has one job: interrupt a person only when something
actually changed. Every duplicate, every "no change since last time",
every stale item sent as if fresh trains readers to ignore the channel,
so the one message that matters gets missed too.

This skill is the gate in front of the send button. Give it a candidate
message and a history of what was already sent; it answers with one of
four decisions and the reasons behind it:

- **SEND** — novel, fresh, or materially changed. Interrupt.
- **HOLD** — probably worth knowing, not worth a ping. Queue it for a digest.
- **MERGE** — a related update to a recent thread. Append, do not re-ping.
- **SILENT** — duplicate, near-duplicate, or explicit no-change. Send nothing.

The honest premise: success often means nothing is sent. A quiet day with
zero messages can be this skill working perfectly, not failing.

## Permissions (declared honestly)

The included `scripts/no_news.py` (Python 3, standard library only):

- **Reads** only the history / held-items JSON files and candidate text
  you point it at.
- **Writes** nothing. Decisions and digests go to stdout; storing history
  and held items is your scheduler's or agent's job.
- **Network:** none. No telemetry, no downloads, no API keys.
- **Subprocesses:** none.
- It does **not** send messages, post anywhere, or monitor anything.
  Without a scheduler (cron, a task runner, your agent's own loop)
  calling it on each candidate, nothing runs and nothing is suppressed.

## When to use it

| Situation | Use |
| --- | --- |
| A monitor/report is about to send and might repeat itself | `evaluate` against sent-history |
| You want a stable ID for a message to dedupe later | `fingerprint` |
| Held items have piled up and it is digest time | `digest` on the held list |
| A channel feels noisy but you cannot say why | Run a week of past sends through `evaluate` in order and count SILENT/HOLD |

Do not use it as a spam filter for other people's mail, a moderation
tool, or a substitute for deciding what is worth reporting in the first
place. It judges repetition and freshness, not importance or truth.

## Decision table

Rules run in this order; the first match wins. Thresholds are flags.

| # | Condition | Decision |
| --- | --- | --- |
| 1 | Explicit no-change wording ("no change", "unchanged", "nothing new", "still pending", ...) and history exists, priority not urgent | SILENT |
| 2 | Explicit no-change wording and no history yet | HOLD |
| 3 | Exact fingerprint already in history, no material change, not urgent | SILENT |
| 4 | Similarity to closest history item >= duplicate threshold (default 0.92), no material change, not urgent | SILENT |
| 5 | Candidate older than the staleness window (default 24 h), priority below high | HOLD |
| 6 | Similarity >= similar threshold (default 0.75), no material change, priority below high | HOLD |
| 7 | Same topic/source as a history item sent within the merge window (default 4 h), similarity >= 0.50, not urgent | MERGE |
| 8 | Low priority, no material change markers, history exists | HOLD |
| 9 | Anything else: novel, materially changed, or high/urgent | SEND |

"Material change" means the candidate carries numbers or status words
(down, resolved, failed, recovered, ...) that the closest history item
does not. A changed number breaks suppression on purpose: "queue depth
14" and "queue depth 340" are not the same news.

Exit codes let a scheduler branch without parsing text:
`0` SEND, `10` HOLD, `11` MERGE, `12` SILENT, `2` bad input.

## Workflow

1. **Keep a history.** Every message actually sent gets appended to a
   JSON list: `{"text": ..., "sent_at": ISO-8601, "topic": ..., "source": ...}`.
   Only `text` is required; topic/source enable MERGE detection.
2. **Evaluate before sending.** Run `evaluate` on each candidate with
   `--topic`/`--source` and, when the candidate describes an older event,
   `--candidate-at` so the staleness window can judge it. Use `--now`
   in tests for reproducible runs.
3. **Act on the decision.** SEND: send it, then append it to history.
   HOLD: append it to a held-items list instead. MERGE: append it to
   the existing thread or held list under the same topic. SILENT: drop
   it, and log the reason so a human can audit the silence.
4. **Digest on a schedule.** Run `digest` on the held list; it dedupes
   by fingerprint, groups by topic/source, and prints one Markdown
   digest. An empty digest exits 12 with "Nothing to send" — that is a
   valid outcome, not an error. Clear the held list only after the
   digest actually went out.
5. **Tune with evidence.** If real news gets suppressed, lower the
   duplicate threshold or shorten the merge window; if noise gets
   through, raise the similar threshold's reach (lower its value) or
   lengthen the staleness hold. Change one knob at a time and replay
   past candidates before trusting the new setting.

## Commands

```bash
# Decide on a candidate
python3 scripts/no_news.py evaluate \
  --history examples/history.json --now 2026-01-01T13:00:00Z \
  --text "API is down, error rate 18%, queue depth 340."
# decision: SEND ... exit 0

python3 scripts/no_news.py evaluate \
  --history examples/history.json --now 2026-01-01T13:00:00Z \
  --text "No change since the morning report; everything is unchanged."
# decision: SILENT ... exit 12

# Stable fingerprint for your own dedupe store
python3 scripts/no_news.py fingerprint --text "API is up, queue depth 14."

# Merge held items into one digest
python3 scripts/no_news.py digest --held examples/held.json

# Machine-readable output anywhere
python3 scripts/no_news.py evaluate --history examples/history.json \
  --text "..." --json
```

Candidate text can also come from `--text-file`. History JSON may be a
bare list or wrapped as `{"messages": [...]}`; held JSON as
`{"held": [...]}`.

## How fingerprinting and similarity work

Normalization lowercases, strips accents, removes URLs and timestamps,
drops punctuation (keeping decimal points between digits), and collapses
whitespace. The fingerprint is the first 16 hex characters of the
SHA-256 of that normalized text, so reformatting, casing, a fresh
timestamp or a new tracking URL do not disguise a duplicate — but a
changed number does change the fingerprint.

Similarity blends a sequence ratio with token Jaccard overlap and takes
the stronger signal. It is a text-overlap measure, not semantic
understanding: a thorough rewrite of the same fact can score low, and
two different facts in the same template can score high. That is why
material-change markers and the reason strings exist — read them before
overriding a decision. See `references/fingerprinting-and-tuning.md`.

## Real examples (from the shipped fixtures, actually run)

History: a deploy report and a weekly metrics report (see
`examples/history.json`). At `--now 2026-01-01T13:00:00Z`:

- Re-sending the deploy report verbatim → **SILENT**, exact duplicate
  fingerprint, exit 12.
- "No change since the morning report; everything is unchanged." →
  **SILENT**, explicit no-change wording after prior messages.
- "API is down, error rate 18%, queue depth 340." → **SEND**, material
  change: new numbers 18%, 340; new status word "down".
- A deploy update three hours after the deploy report, same topic →
  **MERGE**, append to that thread instead of a separate ping.
- `digest` on `examples/held.json` (4 held items, one exact duplicate)
  → one grouped digest of 3 items, 1 duplicate suppressed.

Full captured output is in `demo-run.md`.

## Limits, stated plainly

- **No scheduler, no suppression.** This is a decision function, not a
  monitor. Something must call it for every candidate, keep the history,
  and act on the decision.
- **It does not send.** SEND means "worth sending", not "sent".
- **Text overlap is not meaning.** Paraphrases can slip through;
  same-template different-fact messages can be held. The thresholds are
  starting points, not truths.
- **History quality is everything.** If sent messages are not recorded,
  duplicates look novel. If history includes drafts that never went
  out, real news can be suppressed.
- **No-change detection is a phrase list**, English only. Other
  languages and creative phrasings will not match; similarity and
  fingerprinting still apply.
- **Urgency is trusted.** `--priority urgent` overrides suppression.
  If everything is marked urgent, nothing is suppressed.
- **Staleness needs timestamps.** Without `--candidate-at`, a candidate
  is assumed fresh; the tool cannot know how old the news is.

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| Everything SENDs | History file is empty, or sent messages are not being appended. Check the history your scheduler passes. |
| Real updates get SILENT | Template-heavy messages score as near-duplicates and carry no new numbers/status words. Lower `--duplicate-threshold` reach by raising it toward 0.97, or include the changed value in the candidate text. |
| MERGE never happens | `--topic`/`--source` not passed, or history items lack topic/source, or updates arrive after the merge window. Pass matching labels or widen `--merge-window-hours`. |
| Stale news SENDs | `--candidate-at` not supplied, so age is unknown. Pass the time the candidate describes. |
| Exit code 2 | Bad input: malformed JSON, an item without `text`, a bad timestamp, or a threshold outside 0–1. The error message names the field; `--json` returns it as JSON. |
| Digest is empty | All held items were duplicates, or the held list was already cleared. Exit 12 means "nothing to send", by design. |

## Files

- `scripts/no_news.py` — the decision engine (evaluate / fingerprint / digest)
- `examples/` — history, held items and candidates with expected decisions
- `references/decision-table.md` — the rule order, with worked cases
- `references/fingerprinting-and-tuning.md` — normalization details and tuning
- `tests/run_tests.py` — offline tests, standard library only
