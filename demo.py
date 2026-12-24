"""See the text rules work: no setup, no downloads, no microphone, any operating system.

  python demo.py                       built-in examples
  python demo.py "um check the git hub repo"

This runs only the deterministic half of the app (textproc.py + the word packs) on typed text that imitates raw
speech-recognizer output. The full app adds local speech recognition and an optional local language model.
"""
import sys

import textproc
from appconfig import APP_DIR, DEFAULT_CONFIG, read_pack

EXAMPLES = [
    "um so i ran cube control on the the cluster",
    "can you check the fast api logs and the post gress backup",
    "the j w t expired so o auth stopped working",
    "send it to dave. scratch that. send it to maya on friday",
    "first item new line second item",
    "my guy was in the same room",
]
# (word, start, end) in seconds, as the recognizer reports them: same words, different pauses
PAUSES = [
    ("a thinking pause is not a full stop",
     [("We", 0.0, 0.2), ("should", 0.25, 0.5), ("update", 0.55, 0.9), ("the.", 0.95, 1.1), ("Pricing", 2.0, 2.4), ("page", 2.45, 2.7)]),
    ("a real pause before 'and' earns a comma",
     [("Ship", 0.0, 0.3), ("it", 0.35, 0.5), ("Thursday", 0.55, 1.0), ("and", 1.7, 1.8), ("then", 1.85, 2.0), ("rest", 2.05, 2.4)]),
]


def build_rules():
    vocab = (APP_DIR / "vocab.txt").read_text(encoding="utf-8").splitlines()
    lines = [l for l in vocab if l.strip() and not l.startswith("#")]
    for pack in DEFAULT_CONFIG["word_packs"]:
        lines += read_pack(pack)
    terms, aliases = textproc.parse_vocab([l for l in lines if "=>" not in l])
    return terms, aliases, textproc.compile_rules(aliases + textproc.parse_rules(lines))


def main(texts):
    terms, aliases, compiled = build_rules()
    for raw in texts or EXAMPLES:
        out = textproc.process(raw, DEFAULT_CONFIG, compiled, terms, aliases).rstrip()
        print(f"heard : {raw}\ntyped : {out!r}\n" if "\n" in out else f"heard : {raw}\ntyped : {out}\n")
    if not texts:
        for label, words in PAUSES:
            print(f"pauses: {label}\nheard : {' '.join(w for w, _, _ in words)}\ntyped : {textproc.punctuate_words(words)}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
