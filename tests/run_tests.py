#!/usr/bin/env python3
"""Offline tests for scripts/no_news.py. Standard library only."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCRIPT = BASE / "scripts" / "no_news.py"
NOW = "2026-01-01T13:00:00Z"
HISTORY = [
    {"text": "Deploy finished: API is up, error rate 0.2%, queue depth 14.",
     "sent_at": "2026-01-01T08:00:00Z", "topic": "deploys", "source": "ci"},
    {"text": "Weekly metrics: signups 120, churn 3, revenue index 98.",
     "sent_at": "2026-01-01T09:00:00Z", "topic": "metrics", "source": "analytics"},
]
passed = 0
failed = []


def run(args):
    return subprocess.run([sys.executable, str(SCRIPT)] + args,
                          capture_output=True, text=True)


def check(name, condition, detail=""):
    global passed
    if condition:
        passed += 1
        print("PASS %s" % name)
    else:
        failed.append(name)
        print("FAIL %s %s" % (name, detail))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        hist = tmp / "history.json"
        hist.write_text(json.dumps(HISTORY), encoding="utf-8")
        empty = tmp / "empty.json"
        empty.write_text("[]", encoding="utf-8")

        def ev(text, history=hist, extra=()):
            r = run(["evaluate", "--history", str(history), "--now", NOW,
                     "--text", text, "--json"] + list(extra))
            try:
                return r.returncode, json.loads(r.stdout)
            except json.JSONDecodeError:
                return r.returncode, {"raw": r.stdout, "stderr": r.stderr}

        # Fingerprinting
        r1 = run(["fingerprint", "--text", "API is UP!  Queue depth 14.", "--json"])
        r2 = run(["fingerprint", "--text", "api is up queue depth 14", "--json"])
        check("fingerprint ignores case/punctuation",
              r1.returncode == 0 and json.loads(r1.stdout)["fingerprint"]
              == json.loads(r2.stdout)["fingerprint"])
        r3 = run(["fingerprint", "--text",
                  "Status 2026-01-01T08:00:00Z https://example.com/x API up",
                  "--json"])
        r4 = run(["fingerprint", "--text", "Status API up", "--json"])
        check("fingerprint strips URLs and timestamps",
              json.loads(r3.stdout)["fingerprint"] == json.loads(r4.stdout)["fingerprint"])
        r5 = run(["fingerprint", "--text", "queue depth 15", "--json"])
        r6 = run(["fingerprint", "--text", "queue depth 14", "--json"])
        check("fingerprint keeps numbers",
              json.loads(r5.stdout)["fingerprint"] != json.loads(r6.stdout)["fingerprint"])

        # Decisions
        code, out = ev("Deploy finished: API is up, error rate 0.2%, queue depth 14.")
        check("exact duplicate is SILENT/12",
              code == 12 and out["decision"] == "SILENT", str(out))
        code, out = ev("Deploy finished API is up error rate 0.2% queue depth 14!")
        check("reformatted duplicate is SILENT", out["decision"] == "SILENT", str(out))
        code, out = ev("No change since the morning report; everything is unchanged.")
        check("explicit no-change after history is SILENT",
              code == 12 and out["no_change_phrases"], str(out))
        code, out = ev("No change to report.", history=empty)
        check("no-change with no history is HOLD/10",
              code == 10 and out["decision"] == "HOLD", str(out))
        code, out = ev("API is down, error rate 18%, queue depth 340.")
        check("material change is SEND/0 with new numbers",
              code == 0 and out["decision"] == "SEND"
              and "340" in out["new_numbers"], str(out))
        code, out = ev("A brand new community event was announced for Saturday.")
        check("novel message is SEND", out["decision"] == "SEND", str(out))
        code, out = ev("First ever status report: systems nominal.", history=empty)
        check("first report with empty history is SEND",
              out["decision"] == "SEND", str(out))
        code, out = ev("Deploy finished: API is up, error rate 0.2%, queue depth 14.",
                       extra=["--priority", "urgent"])
        check("urgent overrides duplicate suppression",
              out["decision"] == "SEND", str(out))
        code, out = ev("Weekly metrics signups 120 churn 3 revenue index 98 overall")
        check("near-duplicate without change is suppressed",
              out["decision"] in ("SILENT", "HOLD"), str(out))
        code, out = ev("Deploy update: API is up, error rate 0.4%, queue depth 22, "
                       "one worker restarted.",
                       extra=["--topic", "deploys", "--now", "2026-01-01T11:00:00Z"])
        check("related recent update is MERGE/11",
              code == 11 and out["decision"] == "MERGE", str(out))
        code, out = ev("Deploy update: API is up, error rate 0.4%, queue depth 22, "
                       "one worker restarted.",
                       extra=["--topic", "deploys", "--priority", "urgent",
                              "--now", "2026-01-01T11:00:00Z"])
        check("urgent related update is SEND not MERGE",
              out["decision"] == "SEND", str(out))
        code, out = ev("Old snapshot: signups 99, churn 4.",
                       extra=["--candidate-at", "2025-12-30T00:00:00Z"])
        check("stale candidate is HOLD with stale flag",
              out["decision"] == "HOLD" and out["stale"] is True, str(out))
        code, out = ev("Old snapshot: signups 99, churn 4.",
                       extra=["--candidate-at", "2025-12-30T00:00:00Z",
                              "--priority", "high"])
        check("high priority stale candidate still SENDs with note",
              out["decision"] == "SEND" and any("stale" in r for r in out["reasons"]),
              str(out))
        code, out = ev("Future-dated note about a new release.",
                       extra=["--candidate-at", "2026-01-02T00:00:00Z"])
        check("future candidate timestamp warns, age 0",
              out["candidate_age_hours"] == 0
              and any("future" in r for r in out["reasons"]), str(out))
        code, out = ev("Minor community mention of the guide.",
                       extra=["--priority", "low"])
        check("low priority without change markers is HOLD",
              out["decision"] == "HOLD", str(out))
        code, out = ev("API is up, error rate 0.2%, queue depth 14, all nominal.",
                       extra=["--duplicate-threshold", "0.5",
                              "--similar-threshold", "0.4"])
        check("custom thresholds are honoured and reported",
              out["thresholds"]["duplicate"] == 0.5
              and out["decision"] in ("SILENT", "HOLD"), str(out))
        check("evaluate JSON carries reasons and fingerprint",
              bool(out["reasons"]) and len(out["fingerprint"]) == 16)

        # Digest
        held = tmp / "held.json"
        held.write_text(json.dumps([
            {"text": "Queue depth still 14.", "topic": "deploys"},
            {"text": "Queue depth still 14.", "topic": "deploys"},
            {"text": "Signups 121 today.", "topic": "metrics"},
        ]), encoding="utf-8")
        r = run(["digest", "--held", str(held), "--json"])
        out = json.loads(r.stdout)
        check("digest dedupes and groups held items",
              r.returncode == 0 and out["item_count"] == 2
              and out["duplicates_suppressed"] == 1
              and set(out["groups"]) == {"deploys", "metrics"}, str(out))
        check("digest markdown lists groups",
              "## deploys" in out["markdown"] and "## metrics" in out["markdown"])
        r = run(["digest", "--held", str(empty), "--json"])
        out = json.loads(r.stdout)
        check("empty digest is SILENT/12, nothing to send",
              r.returncode == 12 and out["decision"] == "SILENT"
              and "Nothing to send" in out["markdown"], str(out))
        wrapped = tmp / "wrapped.json"
        wrapped.write_text(json.dumps({"held": [{"text": "One held note."}]}),
                           encoding="utf-8")
        r = run(["digest", "--held", str(wrapped)])
        check("digest accepts wrapped {held: [...]} JSON",
              r.returncode == 0 and "One held note." in r.stdout, r.stdout)

        # Bad input
        bad = tmp / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        r = run(["evaluate", "--history", str(bad), "--text", "hi", "--json"])
        check("malformed history JSON exits 2",
              r.returncode == 2 and "error" in json.loads(r.stdout), r.stdout)
        r = run(["evaluate", "--history", str(tmp / "missing.json"),
                 "--text", "hi", "--json"])
        check("missing history file exits 2", r.returncode == 2)
        notext = tmp / "notext.json"
        notext.write_text(json.dumps([{"sent_at": NOW}]), encoding="utf-8")
        r = run(["evaluate", "--history", str(notext), "--text", "hi", "--json"])
        check("history item without text exits 2", r.returncode == 2)
        r = run(["evaluate", "--history", str(hist), "--text", "   ", "--json"])
        check("empty candidate exits 2", r.returncode == 2)
        r = run(["evaluate", "--history", str(hist), "--text", "hi",
                 "--now", "not-a-date", "--json"])
        check("bad --now exits 2", r.returncode == 2)
        r = run(["evaluate", "--history", str(hist), "--text", "hi",
                 "--duplicate-threshold", "1.5", "--json"])
        check("threshold above 1 exits 2", r.returncode == 2)
        r = run(["evaluate", "--history", str(hist), "--text", "hi",
                 "--duplicate-threshold", "0.5", "--similar-threshold", "0.9",
                 "--json"])
        check("similar above duplicate threshold exits 2", r.returncode == 2)
        r = run(["evaluate", "--history", str(hist), "--text", "hi",
                 "--stale-hours", "-1", "--json"])
        check("negative stale-hours exits 2", r.returncode == 2)
        r = run(["fingerprint", "--text", "!!!", "--json"])
        check("punctuation-only text exits 2", r.returncode == 2)
        r = run(["digest", "--held", str(bad), "--json"])
        check("malformed held JSON exits 2", r.returncode == 2)

        # Human-readable mode and shipped examples
        r = run(["evaluate", "--history", str(hist), "--now", NOW,
                 "--text", "No change at all, unchanged."])
        check("human output names the decision",
              r.returncode == 12 and "decision: SILENT" in r.stdout, r.stdout)
        r = run(["evaluate", "--history", str(BASE / "examples" / "history.json"),
                 "--now", NOW, "--json",
                 "--text", "API is down, error rate 18%, queue depth 340."])
        check("shipped example history evaluates to SEND",
              r.returncode == 0 and json.loads(r.stdout)["decision"] == "SEND")
        r = run(["digest", "--held", str(BASE / "examples" / "held.json"), "--json"])
        out = json.loads(r.stdout)
        check("shipped held example merges to 3 items, 1 duplicate suppressed",
              out["item_count"] == 3 and out["duplicates_suppressed"] == 1, str(out))

    total = passed + len(failed)
    print("\n%d/%d tests passed" % (passed, total))
    if failed:
        print("failed: %s" % ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
