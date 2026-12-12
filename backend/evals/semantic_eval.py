"""Measure the LOCAL-MODEL privacy check. Needs Ollama running.  Run:  python evals/semantic_eval.py"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core import semantic_privacy as sp  # noqa: E402
import privacy_eval as ev  # noqa: E402


def classify(text):
    v = sp.is_sensitive(text)
    return None if v is None else v[0]


def combined(text):
    """What the product actually does: keyword router, then the local-model check."""
    from app.core import gate
    from app.core.profile import private_topics
    return gate.classify(text, private_topics({})).route == "local"


def main():
    if "--combined" in sys.argv:
        return main_combined()
    sets = {
        "tuned private": [p for ps in ev.PRIVATE.values() for p in ps], "tuned benign": ev.BENIGN,
        "held-out private": ev.HELDOUT_PRIVATE, "held-out benign": ev.HELDOUT_BENIGN,
    }
    times = []
    for name, phrases in sets.items():
        want_private = "private" in name
        wrong, unavailable = [], 0
        for p in phrases:
            t = time.time()
            v = classify(p)
            times.append(time.time() - t)
            if v is None:
                unavailable += 1
            elif v != want_private:
                wrong.append(p)
        ok = len(phrases) - len(wrong) - unavailable
        print(f"{name:17} correct {ok}/{len(phrases)}" + (f"  (unavailable: {unavailable})" if unavailable else ""))
        for p in wrong:
            print(f"     {'MISSED' if want_private else 'FALSE POSITIVE'}: {p}")
    print(f"median latency {sorted(times)[len(times)//2]:.2f}s, max {max(times):.2f}s over {len(times)} calls")


def main_combined():
    """End-to-end score of the real gate on all four sets (this is the number that matters)."""
    sets = {
        "tuned private": [p for ps in ev.PRIVATE.values() for p in ps], "tuned benign": ev.BENIGN,
        "held-out private": ev.HELDOUT_PRIVATE, "held-out benign": ev.HELDOUT_BENIGN,
    }
    for name, phrases in sets.items():
        want_private = "private" in name
        wrong = [p for p in phrases if combined(p) != want_private]
        print(f"{name:17} correct {len(phrases) - len(wrong)}/{len(phrases)}")
        for p in wrong:
            print(f"     {'MISSED' if want_private else 'FALSE POSITIVE'}: {p}")


if __name__ == "__main__":
    main()
