"""Regression guard on the keyword layer using the labelled phrases in evals/privacy_eval.py.

The keyword layer alone cannot generalise (that is what the local-model check is for), so only
the sets it was tuned on are asserted here, plus "never flag ordinary requests".
Run `python evals/semantic_eval.py --combined` (needs Ollama) for the end-to-end score.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import privacy_eval as ev  # noqa: E402


def test_keyword_layer_keeps_tuned_private_phrases_local():
    r = ev.run(verbose=False)
    assert r["recall"] >= 0.95, r["missed"]


def test_keyword_layer_never_flags_ordinary_requests():
    assert ev.run(verbose=False)["flagged"] == []
    assert ev.run_heldout(verbose=False)["flagged"] == []  # includes "what is a mortgage"-style general questions


def test_known_conservative_false_positives_are_documented_and_stay_local():
    r = ev.run(verbose=False)
    assert set(r["known_fp_kept_local"]) <= set(ev.KNOWN_FALSE_POSITIVES)
    assert "a river bank walk this weekend" in r["known_fp_kept_local"]


def test_every_labelled_phrase_is_unique_and_sets_do_not_overlap():
    tuned = [p for ps in ev.PRIVATE.values() for p in ps] + ev.BENIGN
    held = ev.HELDOUT_PRIVATE + ev.HELDOUT_BENIGN
    assert len(set(tuned)) == len(tuned) and len(set(held)) == len(held)
    assert not set(tuned) & set(held)
