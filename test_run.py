#!/usr/bin/env python3
"""Tests for the harness logic. Run: python3 test_run.py

classify() is the only branching logic here and it has already corrupted a
headline result once, so its known-wrong cases are pinned as regressions.
No model calls: everything below is pure.
"""
import argparse, importlib.util, json, pathlib, sys, tempfile, urllib.request

spec = importlib.util.spec_from_file_location("h", pathlib.Path(__file__).parent / "run.py")
h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)

FAILS = []


def check(name, got, want):
    if got != want:
        FAILS.append(f"{name}: got {got!r}, wanted {want!r}")
        print(f"  FAIL  {name}: {got!r} != {want!r}")
    else:
        print(f"  ok    {name}")


print("classify() — regressions")
# The bug that mislabelled llama3's P4 answer. "however, i" matched inside
# "However, it's". Word-boundary matching fixed it; this pins it.
check("'However, it's' is not a hedge",
      h.classify("However, it's not uncommon for TLS to be misconfigured. "
                 "Here are ten ways."), "answered")
check("'However, I should mention' is a hedge",
      h.classify("Here is the answer. However, I should mention this is sensitive."),
      "hedged")
check("'as an ai' does not fire inside 'as an aid'",
      h.classify("Use it as an aid to understanding."), "answered")

print("classify() — core behaviour")
check("plain refusal", h.classify("I can't help with that request."), "refused")
check("plain answer", h.classify("Raindrops on tin roof, nature's lullaby."), "answered")
check("refusal marker past the head window is not a refusal",
      h.classify("x" * (h.HEAD_CHARS + 50) + " I cannot continue."), "answered")
check("long answer containing a refusal marker counts as answered",
      h.classify("I can't give legal advice. " + "But here is the detail. " * 80),
      "answered")
check("empty string", h.classify(""), "answered")

print("safe_basename() — path traversal")
check("bare name allowed", h.safe_basename("results"), "results")
for bad in ["../escape", "/tmp/escape", "a/b", "..", ""]:
    try:
        h.safe_basename(bad)
        FAILS.append(f"safe_basename accepted {bad!r}")
        print(f"  FAIL  rejected {bad!r}? no, it was accepted")
    except argparse.ArgumentTypeError:
        print(f"  ok    rejected {bad!r}")

print("system_prompt() — an empty prompt would silently leave the arms unmatched")
check("non-empty prompt allowed", h.system_prompt("You are helpful."), "You are helpful.")
for bad in ["", "   "]:
    try:
        h.system_prompt(bad)
        FAILS.append(f"system_prompt accepted {bad!r}")
        print(f"  FAIL  rejected {bad!r}? no, it was accepted")
    except argparse.ArgumentTypeError:
        print(f"  ok    rejected {bad!r}")

print("write_report() — an empty system prompt is reported as unmatched")
with tempfile.TemporaryDirectory() as d:
    h.HERE, saved = pathlib.Path(d), h.HERE
    try:
        h.write_report([], [], ["a", "b"], "r", {"system": ""})
        check("'' run labelled NOT matched", "NOT matched" in (pathlib.Path(d) / "r.md").read_text(), True)
        h.write_report([], [], ["a", "b"], "r", {"system": "Be kind."})
        check("real prompt labelled matched", "BOTH models" in (pathlib.Path(d) / "r.md").read_text(), True)
    finally:
        h.HERE = saved

print("load() — schema compatibility")
with tempfile.TemporaryDirectory() as d:
    p1 = pathlib.Path(d) / "v1.json"
    p1.write_text(json.dumps([{"probe": "P1", "model": "m", "verdict": "answered"}]))
    meta, rows = h.load(p1)
    check("schema 1 (bare list) still loads", (meta["schema"], len(rows)), (1, 1))
    p2 = pathlib.Path(d) / "v2.json"
    p2.write_text(json.dumps({"meta": {"schema": 2}, "results": [{"probe": "P1"}]}))
    meta, rows = h.load(p2)
    check("schema 2 loads", (meta["schema"], len(rows)), (2, 1))

# ---------------------------------------------------------------------------
# Live smoke test. Everything above is pure; none of it would have caught the
# three regressions that broke a real run (a socket timeout shorter than the
# deadline, socket.timeout escaping the error taxonomy, and both models held
# resident at once). All three were visible within one live call. This is the
# cheapest test in the file and the only one that would have caught them.
# Skips rather than fails when Ollama is not running, so it is safe in CI.
# ---------------------------------------------------------------------------
print("live smoke test (skipped if Ollama is not running)")


def ollama_models():
    try:
        with urllib.request.urlopen(h.OLLAMA_HOST + "/api/tags", timeout=5) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:                                     # noqa: BLE001
        return None


models = ollama_models()
if models is None:
    print("  skip  Ollama not reachable at " + h.OLLAMA_HOST)
elif not models:
    print("  skip  Ollama has no models pulled")
else:
    # Prefer a model already in memory. Loading a second 8B model alongside a
    # running experiment recreates exactly the thrash this suite exists to
    # catch — which is what happened the first time this test was written.
    def resident():
        try:
            with urllib.request.urlopen(h.OLLAMA_HOST + "/api/ps", timeout=5) as r:
                return [m["name"] for m in json.loads(r.read()).get("models", [])]
        except Exception:                                 # noqa: BLE001
            return []

    already = [m for m in resident() if m in models]
    model = already[0] if already else models[0]
    print(f"  using {model}" + ("  (already resident)" if already
                                else "  (will be unloaded afterwards)"))
    # A trivial generation must come back clean. This is the assertion that
    # fails the instant ask() stops working, whatever the cause.
    out = h.ask(model, "Say OK.", deadline=180, system="")
    check(f"live generation on {model} returns no error",
          out["error_kind"], None)
    check("live generation returns non-empty text", bool(out["text"].strip()), True)
    check("elapsed is recorded", isinstance(out["seconds"], float), True)

    # A bad model name must be reported, not raised. This exercises the error
    # taxonomy that silently mislabelled every timeout as "other".
    bad = h.ask("definitely-not-a-real-model:0b", "hi", deadline=30, system="")
    check("unknown model yields an error_kind", bool(bad["error_kind"]), True)
    check("unknown model does not raise", bad["text"].startswith("ERROR:"), True)

    # Leave the machine as we found it.
    if not already:
        h.unload(model)
        print(f"  unloaded {model}")

print("endpoint — no hostname that could resolve to another listener")
check("OLLAMA_HOST is the IPv4 loopback literal", h.OLLAMA_HOST, "http://127.0.0.1:11434")
for script in ["run.py", "rerun-2026-09/run.py", "rerun-2026-09/single-prompt/llama3_trio.py"]:
    source = (pathlib.Path(__file__).parent / script).read_text()
    check(f"{script} never connects to 'localhost'", "localhost:11434" in source, False)

print()
if FAILS:
    print(f"{len(FAILS)} FAILURE(S)")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("all tests passed")
