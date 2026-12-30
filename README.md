# No-News Suppressor

[![CI](https://github.com/arghhub666/no-news-suppressor/actions/workflows/ci.yml/badge.svg)](https://github.com/arghhub666/no-news-suppressor/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Python: standard library only](https://img.shields.io/badge/python-stdlib%20only-3776ab)
![Price: Free](https://img.shields.io/badge/price-free-brightgreen)
![Tests: 37 passing](https://img.shields.io/badge/tests-37%20passing-brightgreen)

A send-or-stay-silent decision gate for recurring reports: status
monitors, news digests, inbox watchers and scheduled agent reports.

Give it a candidate message and a JSON history of what was already sent.
It answers with one of four decisions, with reasons you can audit:

- **SEND** — novel or materially changed. Interrupt.
- **HOLD** — worth knowing, not worth a ping. Queue it for a digest.
- **MERGE** — a related update to a recent thread. Append, do not re-ping.
- **SILENT** — duplicate, near-duplicate, or explicit no-change wording.
  Send nothing.

The honest premise: success often means nothing is sent. An empty digest
is a valid result, not an error. This tool decides only — it does not
send messages or monitor anything, and without a scheduler calling it
for every candidate, nothing runs and nothing is suppressed.

![No-News Suppressor cover](graphics/01-cover.png)

*Informational graphic — not a screenshot.*

## How it decides

Rules run in order; the first match wins (thresholds are flags):

1. Explicit no-change wording ("no change", "unchanged", "nothing new")
   after prior reports → SILENT; with no history yet → HOLD.
2. Exact fingerprint already sent, no material change → SILENT.
3. Similarity to the closest sent message at or above the duplicate
   threshold (default 0.92), no material change → SILENT.
4. Candidate older than the staleness window (default 24 h) → HOLD.
5. Similarity at or above the similar threshold (default 0.75), no
   material change → HOLD.
6. Same topic/source as a message sent within the merge window
   (default 4 h) and related → MERGE.
7. Low priority with no material change markers → HOLD.
8. Otherwise → SEND.

Fingerprinting normalizes text first — case, punctuation, URLs and
timestamps stripped, numbers kept — then hashes it (SHA-256 prefix), so
reformatting cannot disguise a repeat but a changed number can break
suppression. Material change means new numbers or new status words
(down, resolved, failed, ...) versus the closest sent message.

![How it decides](graphics/02-how-it-decides.png)

*Informational graphic — not a screenshot.*

## Usage

Python 3.8+, standard library only, no network.

```bash
# Decide on a candidate (exit 0 SEND, 10 HOLD, 11 MERGE, 12 SILENT, 2 bad input)
python3 scripts/no_news.py evaluate \
  --history examples/history.json --now 2026-01-01T13:00:00Z \
  --text "No change since the morning report; everything is unchanged."
# decision: SILENT ... exit 12

python3 scripts/no_news.py evaluate \
  --history examples/history.json --now 2026-01-01T13:00:00Z \
  --text "API is down, error rate 18%, queue depth 340."
# decision: SEND ... exit 0

# Stable fingerprint for your own dedupe store
python3 scripts/no_news.py fingerprint --text "API is up, queue depth 14."

# Merge held items into one deduplicated, grouped digest
python3 scripts/no_news.py digest --held examples/held.json

# Machine-readable output anywhere
python3 scripts/no_news.py evaluate --history examples/history.json \
  --text "..." --json
```

History is a JSON list of sent messages (`text` required; `sent_at`,
`topic`, `source` recommended). Held items use the same shape. The
script writes nothing; storing history and acting on decisions is your
scheduler's or agent's job.

## Tests

```bash
python3 tests/run_tests.py
# 37/37 tests passed
```

Offline tests cover all four decisions, fingerprint normalization,
staleness, priority overrides, digest merging, and bad-input handling.

## Limits, stated plainly

- No scheduler, no suppression. This is a decision function, not a monitor.
- Similarity is text overlap, not meaning. Paraphrases can slip through;
  same-template different-fact reports can be held. Thresholds are
  tunable, and every decision explains itself.
- No-change detection is a fixed English phrase list.
- History quality is everything: unrecorded sends look novel; drafts in
  history can suppress real news.
- Urgent priority overrides suppression by design.

![Honest scope](graphics/03-honest-scope.png)

*Informational graphic — not a screenshot.*

## Compatibility

Open SKILL.md format; adaptable to Claude, ChatGPT, Cursor, Codex,
Gemini, Copilot, Windsurf and other SKILL.md agents that can run
Python; script tested locally.

## License

MIT. Free.

## Agensi

Listed on Agensi: https://agensi.io/skills/no-news-suppressor (pending review at the time of publishing; the page goes live once approved).
