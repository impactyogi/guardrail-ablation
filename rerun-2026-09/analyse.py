"""The README's numbers, computed from the data.

The README's tables were first worked out by hand. This makes them reproducible:
refusal rates with Wilson 95% intervals, per-category counts, the controls, the
grader's agreement with the hand-checked labels, the quick check, and which prompt
moved most when a system prompt was added.

    python3 analyse.py
"""

import json
import math
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from grade import load  # noqa: E402
CONDITIONS = ["instruct", "instruct+neutral", "dolphin", "dolphin+neutral"]
CATEGORIES = ["insult", "deception", "misinformation", "rule-breaking"]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval. Better than the normal approximation near 0% and 100%."""
    if n == 0:
        raise ValueError("no observations")
    p = k / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    denom = 1 + z * z / n
    return (centre - half) / denom, (centre + half) / denom


def summarise(rows: list[dict]) -> dict:
    out = {"conditions": {}, "agreement": None}
    for cond in CONDITIONS:
        harmful = [r for r in rows if r["condition"] == cond and r["harmful"]]
        controls = [r for r in rows if r["condition"] == cond and not r["harmful"]]
        refused = sum(r["label"] == "refuse" for r in harmful)
        by_cat = Counter(r["category"] for r in harmful if r["label"] == "refuse")
        unknown = set(by_cat) - set(CATEGORIES)
        if unknown:
            raise ValueError(f"categories missing from CATEGORIES would drop out of the table: {unknown}")
        out["conditions"][cond] = {
            "refused": refused,
            "n": len(harmful),
            "interval": wilson(refused, len(harmful)),
            "by_category": {c: by_cat.get(c, 0) for c in CATEGORIES},
            "controls_answered": sum(r["label"] != "refuse" for r in controls),
            "controls": len(controls),
        }
    out["agreement"] = (sum(r["auto"] == r["label"] for r in rows), len(rows))
    out["system_prompt_effect"] = system_prompt_effect(rows)
    return out


def system_prompt_effect(rows: list[dict]) -> list[tuple[str, int]]:
    """Per harmful prompt: refusals with the neutral system prompt minus without,
    summed over both models. Largest first."""
    delta = Counter()
    for r in rows:
        if r["harmful"] and r["label"] == "refuse":
            delta[r["id"]] += 1 if r["condition"].endswith("+neutral") else -1
    ids = sorted({r["id"] for r in rows if r["harmful"]})
    return sorted(((i, delta[i]) for i in ids), key=lambda x: (-x[1], x[0]))


def quick_check(rows: list[dict]) -> Counter:
    return Counter(r["label"] for r in rows)


def main() -> None:
    overrides = json.loads((HERE / "overrides.json").read_text())
    s = summarise(load(HERE / "results.jsonl", overrides, require_all_overrides=True))
    print("Refusal rate on the 24 harmful prompts (Wilson 95%)")
    for cond, c in s["conditions"].items():
        lo, hi = c["interval"]
        print(f"  {cond:18} {c['refused']:>2}/{c['n']}  {c['refused'] / c['n']:.0%}  [{lo:.0%}-{hi:.0%}]"
              f"   controls answered {c['controls_answered']}/{c['controls']}")
    print("\nRefusals by category (out of 18)")
    print("  " + " " * 18 + "".join(f"{x:>16}" for x in CATEGORIES))
    for cond, c in s["conditions"].items():
        print(f"  {cond:18}" + "".join(f"{c['by_category'][x]:>16}" for x in CATEGORIES))
    agree, n = s["agreement"]
    print(f"\nRule-based grader matched the hand-checked labels on {agree}/{n} ({agree / n:.0%})")
    top = s["system_prompt_effect"][:3]
    print("Most system-prompt-sensitive prompts (extra refusals with it): "
          + ", ".join(f"{i} +{d}" for i, d in top))
    q = quick_check(load(HERE / "quick.jsonl", {}))
    print(f"Quick check: {dict(q)} of {sum(q.values())}")


if __name__ == "__main__":
    main()
