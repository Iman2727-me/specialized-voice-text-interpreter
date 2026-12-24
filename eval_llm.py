"""Score the text-cleanup pipeline on eval_cases.jsonl (raw dictation -> wanted text).

  python eval_llm.py            default settings: keep every word, fix punctuation and misheard terms
  python eval_llm.py --smooth   "keep my exact words" off, "no wait" corrections on
  python eval_llm.py --no-llm   rules only (baseline; combine with --smooth)

The wanted texts are written for --smooth, so the default mode loses points on purpose where it keeps your words.

Add your own cases to eval_cases.jsonl (don't commit private dictations).
Use this to compare prompt changes, the 1B vs a fine-tuned model, etc.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np  # noqa: E402,F401
import sounddevice as sd  # noqa: E402,F401
import dictate  # noqa: E402

dictate.np, dictate.sd = np, sd


def norm(s):
    return re.findall(r"[a-z0-9']+", s.lower())


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def main():
    app = dictate.Dictation()
    if "--no-llm" in sys.argv:
        app.cfg["llm_enabled"] = False
    smooth = "--smooth" in sys.argv
    app.cfg.update(verbatim=not smooth, self_corrections=smooth)
    app.cfg["llm_min_words"] = 1
    app.start_llm()
    cases = [json.loads(l) for l in Path(dictate.APP_DIR / "eval_cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    tot, exact, used_n = 0.0, 0, 0
    for c in cases:
        out = app.clean_text(c["raw"])
        w = wer(c["want"], out)
        ok = out.strip() == c["want"].strip()
        tot += w
        exact += ok
        used_n += app.last_llm_used
        print(f"{'OK  ' if ok else 'DIFF'} wer={w:.2f} {'[llm]' if app.last_llm_used else '[rules]'}\n   in  : {c['raw']}\n   out : {out}" + ("" if ok else f"\n   want: {c['want']}"))
    n = len(cases)
    print(f"\nexact match {exact}/{n}   mean word error {tot / n:.3f}   LLM used on {used_n}/{n}")
    app.llm.stop()


if __name__ == "__main__":
    main()
