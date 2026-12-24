"""Pure text processing for Specialized Voice-Text Interpreter (no audio, no OS calls) so it is easy to test.

Everything here is deterministic and runs locally: vocabulary snapping, replacement rules,
filler removal, voice commands, and learning new rules from a user's edit.
"""
import difflib
import re

WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\-]*")

# Very common English words. Used so fuzzy matching never "corrects" ordinary speech into a
# vocabulary term, and so we never auto-learn a rule like "their => there".
COMMON = set("""
a about above after again all also am an and any are as at be because been before being between both but by
can could did do does doing done down during each either else even ever every few for from get gets got had has
have having he her here hers herself him himself his how i if in into is it its itself just let like make many may
me might more most much must my myself no nor not now of off on once one only or other our ours out over own same
say see she should so some such than that the their theirs them then there these they this those through to too
under until up us use very want was we well were what when where which while who whom why will with would yes yet
you your yours yourself go going gone know think look looks looked take took give gave come came need needs time
way work works worked day good new old right left back first last long great little big small high low next
thing things people year years man men woman women say says said tell told ask asked try tried call called put
set run ran add added send sent open close check change changed move moved read write wrote find found keep kept
show showed help helped start started stop stopped turn turned feel felt seem seemed leave left mean means meant
sure okay ok yeah hey hi hello thanks thank please sorry maybe really actually basically totally probably
today tomorrow yesterday morning night week month home house room door off
""".split())

HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching!", "thanks for watching.",
    "you", "you.", "bye", "bye.", "bye bye", "bye-bye.", "okay", "okay.", "so", "uh", "um", "hmm",
    "[blank_audio]", "(silence)", "[silence]", ".", "the end", "the end.",
    "subtitles by the amara.org community",
}

FILLER_RE = re.compile(r"(?<![\w-])(?:uh-huh|mm-hmm|mhm|u+m+|u+h+|u+hm+|e+r+m*|a+h+m*|e+h+|h+m+|m+m+h*m*)(?![\w-])[,.]?\s*",
                       re.IGNORECASE)

# "so,", "you know,", "like," ... only when they're clearly filler: set off by commas or opening a sentence
_FILLER_WORDS = r"(?:so|well|okay so|ok so|alright so|all right so|i mean|you know|like|basically|so yeah|yeah so)"
FILLER_START_RE = re.compile(r"(^|(?<=[.!?]\s)|(?<=\n))(?:" + _FILLER_WORDS + r"\s*,\s*)+", re.IGNORECASE)
FILLER_MID_RE = re.compile(r",\s*(?:you know|like|i mean|basically|kind of|sort of)\s*,\s*", re.IGNORECASE)
FILLER_END_RE = re.compile(r",\s*(?:you know|like)\s*([.!?]|$)", re.IGNORECASE)
REPEAT_RE = re.compile(r"\b(\w+(?:'\w+)?(?:\s+\w+(?:'\w+)?){1,3})(?:,?\s+\1\b)+", re.IGNORECASE)


def remove_filler_phrases(text):
    """'So, like, I think, you know, it's fine, you know.' -> 'I think it's fine.'  'I think I think' -> 'I think'."""
    text = REPEAT_RE.sub(lambda m: m.group(1), text)
    for _ in range(2):
        text = FILLER_START_RE.sub(lambda m: m.group(1), text)
        text = FILLER_MID_RE.sub(" ", text)
    text = FILLER_END_RE.sub(lambda m: m.group(1), text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# ---------- vocabulary / rule files ----------
def parse_vocab(lines):
    """Lines look like `Term` or `Term | sounds like this | or this`.
    Returns (terms, alias_rules) where alias_rules is a list of (spoken, written)."""
    terms, rules = [], []
    for line in lines:
        parts = [p.strip() for p in line.split("|")]
        term = parts[0]
        if not term:
            continue
        terms.append(term)
        for alias in parts[1:]:
            if alias:
                rules.append((alias, term))
    return terms, rules


def parse_rules(lines):
    rules = []
    for line in lines:
        if "=>" in line:
            src, dst = (p.strip() for p in line.split("=>", 1))
            if src:
                rules.append((src, dst))
    return rules


def compile_rules(pairs):
    """Longest source first so 'cube control' wins over 'cube'."""
    compiled = []
    for src, dst in sorted(pairs, key=lambda p: -len(p[0])):
        # whole words only, and never inside a bigger token like llama.cpp, shadcn/ui or Next.js
        pattern = re.compile(r"(?<![\w'])(?<!\w[./_-])" + re.escape(src).replace(r"\ ", r"\s+") + r"(?![\w'])(?![./_-]\w)",
                             re.IGNORECASE)
        compiled.append((pattern, dst))
    return compiled


def apply_rules(text, compiled):
    for pattern, dst in compiled:
        text = pattern.sub(lambda m, d=dst: d, text)
    return text


# ---------- phonetics / fuzzy snapping ----------
def phonetic_key(s):
    s = re.sub(r"[^a-z0-9]", "", s.lower())
    if not s:
        return ""
    for a, b in (("kn", "n"), ("wr", "r"), ("ph", "f"), ("ck", "k"), ("gh", ""), ("wh", "w"), ("sch", "sk"),
                 ("tch", "ch"), ("dge", "j"), ("tion", "shn"), ("sion", "shn"), ("x", "ks"), ("q", "k"),
                 ("z", "s"), ("ce", "se"), ("ci", "si"), ("cy", "sy"), ("c", "k"), ("w", "")):
        s = s.replace(a, b)
    s = s[0] + re.sub(r"[aeiouy]", "", s[1:])  # keep first letter, drop later vowels
    s = re.sub(r"(.)\1+", r"\1", s)
    s = s.replace("d", "t").replace("g", "k").replace("b", "p").replace("v", "f")
    return s


def _key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def snap_to_vocab(text, terms, threshold=0.84, aliases=()):
    """Replace near-miss words/phrases (1-3 words) with the closest vocabulary term.
    Conservative: skips windows made only of very common words, and short terms need a
    near-exact match."""
    if not terms:
        return text
    term_info = []
    for t in terms:
        k = _key(t)
        if len(k) >= 3:
            term_info.append((t, k, phonetic_key(t)))
    # Spoken forms you taught it (aliases / learned fixes) also attract near-misses to the written form.
    for spoken, written in aliases:
        k = _key(spoken)
        if len(k) >= 4 and spoken.lower() != written.lower():
            term_info.append((written, k, phonetic_key(spoken)))
    if not term_info:
        return text

    matches = list(WORD_RE.finditer(text))
    out, i, last = [], 0, 0
    while i < len(matches):
        replaced = False
        for n in (3, 2, 1):
            if i + n > len(matches):
                continue
            window = matches[i:i + n]
            # words must be separated by plain whitespace only (no punctuation between)
            if any(text[window[j].end():window[j + 1].start()].strip() for j in range(n - 1)):
                continue
            span_text = text[window[0].start():window[-1].end()]
            words = [m.group(0).lower() for m in window]
            a, b = window[0].start(), window[-1].end()
            glued_after = b + 1 < len(text) and text[b] in "./_-" and text[b + 1].isalnum()
            glued_before = a >= 2 and text[a - 1] in "./_-" and text[a - 2].isalnum()
            if glued_after or glued_before:
                continue
            if all(w in COMMON for w in words):
                continue
            if n > 1 and (words[0] in COMMON or words[-1] in COMMON):
                continue  # never swallow 'to', 'and', 'is'... at the edges of a phrase
            wk, wp = _key(span_text), phonetic_key(span_text)
            if len(wk) < 3:
                continue
            # real English words ("rates", "foot") only change on an exact match, never on a sound-alike guess
            all_real = bool(DICTIONARY) and all(w.replace("'", "") in DICTIONARY for w in words)
            best, best_score = None, 0.0
            for term, tk, tp in term_info:
                if abs(len(wk) - len(tk)) > max(1, round(0.2 * len(tk))):
                    continue
                if wk == tk:
                    best, best_score = term, 1.0  # exact (maybe different case/spacing) -> canonical spelling
                    break
                if all_real:
                    continue
                ratio = difflib.SequenceMatcher(None, wk, tk).ratio()
                score = 0.0
                thr = threshold - 0.04 if n > 1 else threshold  # two uncommon words matching is stronger evidence
                if ratio >= thr and (len(tk) >= 5 or ratio >= 0.9):
                    score = ratio
                elif len(tk) >= 5 and len(wk) >= 4 and wp and wp == tp and ratio >= 0.6:
                    score = 0.8 + ratio * 0.1
                if score > best_score:
                    best, best_score = term, score
            if best is not None and span_text != best:
                out.append(text[last:window[0].start()])
                out.append(best)
                last = window[-1].end()
                i += n
                replaced = True
                break
            if best is not None and span_text == best:
                i += n
                replaced = True
                break
        if not replaced:
            i += 1
    out.append(text[last:])
    return "".join(out)


# ---------- cleanup & voice commands ----------
def remove_stutters(text):
    """'the the database' -> 'the database' (any word repeated back to back)."""
    return re.sub(r"\b(\w+)(\s+\1\b)+", lambda m: m.group(1), text, flags=re.IGNORECASE)


SELF_CORRECT_RE = re.compile(r"[\s,.]*\b(?:no wait|wait no|oh wait|actually no|sorry i meant)\b[\s,.]*", re.IGNORECASE)


def _norm_words(words):
    return [w.lower().strip(",.!?") for w in words]


def apply_self_corrections(text):
    """'send it to sam no wait send it to dave' -> 'send it to dave'.
    When the words after the marker repeat the start of what came just before (>= 2 words), the earlier
    attempt is replaced by the corrected one. Anything we can't match safely is left for the LLM/you."""
    pos = 0
    while True:
        m = SELF_CORRECT_RE.search(text, pos)
        if not m:
            return text
        a, b = text[:m.start()].split(), text[m.end():].split()
        replaced = False
        for n in range(min(len(b), 8), 1, -1):
            head = _norm_words(b[:n])
            for i in range(len(a) - n - 1, -1, -1):
                if _norm_words(a[i:i + n]) == head and 1 <= len(a) - (i + n) <= 5:
                    text = " ".join(a[:i] + b)
                    replaced = True
                    break
            if replaced:
                break
        pos = 0 if replaced else m.end()


def remove_fillers(text):
    text = FILLER_RE.sub("", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def apply_scratch_that(text):
    """'... first idea. Scratch that. Better idea.' -> 'Better idea.'"""
    pattern = re.compile(r"[\s,.]*\b(?:scratch that|delete that|strike that)\b[\s,.!]*", re.IGNORECASE)
    while True:
        m = pattern.search(text)
        if not m:
            return text
        before, after = text[:m.start()], text[m.end():]
        cut = max(before.rfind(". "), before.rfind("? "), before.rfind("! "), before.rfind("\n"))
        before = before[:cut + 1].rstrip() if cut != -1 else ""
        text = (before + " " + after).strip() if before else after.strip()


def apply_newlines(text):
    text = re.sub(r"[\s,.]*\bnew paragraph\b[\s,.]*", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"[\s,.]*\b(?:new line|next line)\b[\s,.]*", "\n", text, flags=re.IGNORECASE)
    return text


def tidy(text):
    text = re.sub(r"[ \t]+([,.!?;:])(?=\s|$|[\"')\]])", r"\1", text)  # "word ." -> "word." but keep " .env"
    text = re.sub(r"([,.!?;:])\1+", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    # capitalize the start and after sentence ends (only if lowercase letter follows)
    text = re.sub(r"^(\s*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    text = re.sub(r"(?<![\w'])i(?=(?:'(?:m|ll|ve|d))?(?![\w']))", "I", text)
    text = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    return text.strip()


QUESTION_STARTS = {"what", "who", "whom", "whose", "when", "where", "why", "how", "which", "can", "could", "would",
                   "should", "is", "are", "do", "does", "did", "will", "was", "were", "have", "has", "am", "may"}


def ensure_end_punctuation(text):
    """Add a final . or ? to each line that ends a real sentence without one (4+ words)."""
    out = []
    for line in text.split("\n"):
        t = line.rstrip()
        if len(t.split()) >= 4 and t[-1] not in ".?!:;)\"'" and t[-1].isalnum():
            first = t.split()[0].lower().strip(",")
            t += "?" if first in QUESTION_STARTS else "."
        out.append(t)
    return "\n".join(out)


def is_hallucination(text, speech_seconds):
    t = text.strip().lower()
    return t in HALLUCINATIONS and speech_seconds < 2.0


def process(text, cfg, compiled_rules, terms, aliases=()):
    """Full deterministic pipeline: raw recognizer text -> final text."""
    text = text.strip()
    if cfg.get("remove_fillers", True):
        text = remove_fillers(text)
        text = remove_stutters(text)
        if cfg.get("filler_strong", False):
            text = remove_filler_phrases(text)
    if cfg.get("self_corrections", False):
        text = apply_self_corrections(text)
    if cfg.get("voice_commands", True):
        text = apply_scratch_that(text)
        text = apply_newlines(text)
    text = apply_rules(text, compiled_rules)  # explicit rules win...
    if cfg.get("snap_to_vocab", True):  # ...then fuzzy-snap whatever near-misses remain
        text = snap_to_vocab(text, terms, cfg.get("snap_threshold", 0.84), aliases)
    text = tidy(text)
    if cfg.get("end_punctuation", True):
        text = ensure_end_punctuation(text)
    if cfg.get("trailing_space") and text and not text.endswith(chr(10)):
        text += " "
    return text


# ---------- learning from the user's corrections ----------
def learn_from_edit(old, new):
    """Compare what the app produced with what the user fixed it to.
    Returns (rules, vocab_terms, skipped): rules are (src, dst); skipped are too-common to auto-learn."""
    old_t = [m.group(0) for m in WORD_RE.finditer(old)]
    new_t = [m.group(0) for m in WORD_RE.finditer(new)]
    sm = difflib.SequenceMatcher(None, [w.lower() for w in old_t], [w.lower() for w in new_t], autojunk=False)
    rules, vocab, skipped = [], [], []
    # case-only changes (github -> GitHub) are caught by comparing original-case tokens too
    sm_case = difflib.SequenceMatcher(None, old_t, new_t, autojunk=False)
    for tag, i1, i2, j1, j2 in sm_case.get_opcodes():
        if tag != "replace":
            continue
        src, dst = " ".join(old_t[i1:i2]), " ".join(new_t[j1:j2])
        if (i2 - i1) > 4 or (j2 - j1) > 4 or src == dst:
            continue
        if all(w.lower() in COMMON for w in src.split()) and src.lower() != dst.lower():
            skipped.append((src, dst))
            continue
        rules.append((src, dst))
        for w in dst.split():
            if w.lower() not in COMMON and len(w) >= 3 and w not in vocab:
                vocab.append(w)
    return rules, vocab, skipped


# ---------- voice training & smart glossaries ----------
def heard_term(heard, prefix, suffix):
    """What the recognizer wrote where the term should be, in a sentence `prefix TERM suffix`.
    The words around the term are used as anchors. Returns None if it can't be located reliably."""
    h = [m.group(0) for m in WORD_RE.finditer(heard)]
    hl = [w.lower() for w in h]
    pre = [w.lower() for w in WORD_RE.findall(prefix)]
    suf = [w.lower() for w in WORD_RE.findall(suffix)]
    expected = pre + ["\x00term\x00"] + suf
    sm = difflib.SequenceMatcher(None, expected, hl, autojunk=False)
    j_pre, j_suf = -1, None
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            i, j = a + k, b + k
            if i < len(pre):
                j_pre = max(j_pre, j)
            elif i > len(pre) and j_suf is None:
                j_suf = j
    if j_pre == -1 and j_suf is None:
        return None
    j_suf = len(h) if j_suf is None else j_suf
    span = h[j_pre + 1:j_suf]
    while len(span) > 1 and span[0].lower() in ARTICLES:   # "the my ga" -> "my ga"
        span = span[1:]
    while len(span) > 1 and span[-1].lower() in ARTICLES:
        span = span[:-1]
    return " ".join(span) if span else ""


ARTICLES = {"the", "a", "an"}
DICTIONARY = set()   # real English words (filled from the speech model's word list by load_dictionary)


def load_dictionary(tokenizer_json):
    """Use the Whisper tokenizer's whole-word tokens as an offline English word list."""
    import json
    try:
        vocab = json.load(open(tokenizer_json, encoding="utf-8"))["model"]["vocab"]
        DICTIONARY.update(t[1:].lower() for t in vocab if t.startswith("Ġ") and t[1:].isalpha() and len(t) > 3)
    except Exception:
        pass
    return len(DICTIONARY)


def good_alias(alias, term, other_terms=()):
    """Is `alias` (what was heard) safe to always turn into `term`? Never hijack everyday words, and never
    learn something that is (or sounds more like) one of your other words."""
    words = [w.lower() for w in WORD_RE.findall(alias or "")]
    if not words or len(words) > 5:
        return False
    if _key(alias) == _key(term):
        return False  # same letters, just spacing/case: already handled
    if all(w in COMMON for w in words):
        return False
    if re.search(r"[0-9]", alias) and not re.search(r"[0-9]", term):
        return False  # stray numbers ("fast -18i"): recognizer noise, not how you say it
    if re.search(r"[^\w\s'.-]", alias) or re.search(r"(^|\s)[-.]", alias):
        return False
    score = sounds_like(alias, term)
    if score < 0.5:
        return False  # doesn't sound anything like the word (e.g. you read a different word there)
    for t in other_terms:
        if t != term and (_key(t) == _key(alias) or sounds_like(alias, t) > score):
            return False  # that's (closer to) a different word of yours
    if DICTIONARY:
        if len(words) == 1 and words[0] in DICTIONARY:
            return False  # e.g. "guy": a real word must stay a real word
        if all(w in DICTIONARY or w in COMMON for w in words) and any(w in COMMON for w in words):
            return False  # e.g. "my guy": an everyday phrase
    return True


def sounds_like(a, b):
    """0..1: how alike two spellings look or sound ("chain lid" ~ "Chainlit" high, "red tale" ~ "Chainlit" low)."""
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return 0.0
    spell = difflib.SequenceMatcher(None, ka, kb).ratio()
    pa, pb = phonetic_key(a), phonetic_key(b)
    sound = difflib.SequenceMatcher(None, pa, pb).ratio() if pa and pb else 0.0
    return max(spell, sound)


def relevant_terms(text, terms, limit=25):
    """Terms that plausibly appear (maybe misheard) in `text`: exact, sound-alike or close spelling."""
    words = [m.group(0).lower() for m in WORD_RE.finditer(text)]
    grams = set()
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            grams.add(_key(" ".join(words[i:i + n])))
    grams = {g for g in grams if len(g) >= 3}
    sounds = {phonetic_key(g) for g in grams if len(g) >= 4}
    out = []
    for t in terms:
        k = _key(t)
        if len(k) < 3:
            continue
        hit = k in grams or (len(k) >= 4 and phonetic_key(t) in sounds)
        if not hit:
            for g in grams:
                if g[0] == k[0] and abs(len(g) - len(k)) <= 3 and difflib.SequenceMatcher(None, g, k).ratio() >= 0.75:
                    hit = True
                    break
        if hit:
            out.append(t)
            if len(out) >= limit:
                break
    return out


# ---------- punctuation from your pauses ----------
# A sentence can't end on these ("update the. Pricing page"), so a period after them is always a mistake.
CANT_END = {"the", "a", "an", "of", "and", "or", "but", "with", "for", "my", "your", "our", "their", "its", "from",
            "by", "than", "because", "if", "into", "whether", "should", "would", "could", "can", "will", "must",
            "might", "to", "very", "really", "some", "any", "this", "these", "those", "about", "like", "just"}
# A real pause before these deserves a comma ("Thursday [pause] and then" -> "Thursday, and then").
COMMA_BEFORE = {"and", "but", "so", "then", "plus", "which", "though", "although", "whereas", "while"}
# These continue the same sentence: a period right before them is always a wrong split ("today. Or wait").
CONTINUES = {"or", "because", "than", "until", "unless", "whether", "nor", "which", "whereas", "although"}
# Openers that get a comma, not a period ("Honestly. I'm not sure" -> "Honestly, I'm not sure").
OPENERS = {"honestly", "okay", "ok", "so", "well", "basically", "actually", "anyway", "alright", "yeah", "right",
           "also", "plus", "now", "first", "second", "third", "finally", "personally", "frankly", "obviously"}
# After a long pause, these usually start a whole new sentence.
SENTENCE_START = {"okay", "ok", "alright", "anyway", "also", "oh", "yeah", "yes", "thanks", "now", "next",
                  "honestly", "basically", "actually", "first", "second", "finally", "let's", "lets", "please"}
DEFAULT_PAUSES = {"none": 0.25, "comma": 0.45, "sentence": 0.85}


def _core(w):
    return re.sub(r"[^a-z0-9']", "", w.lower())


def _trail(w):
    m = re.search(r"([.,?!;:]+)$", w.strip())
    return m.group(1) if m else ""


def punctuate_words(words, profile=None):
    """words: [(text, start_s, end_s)] from the recognizer. Uses where you actually paused to fix punctuation:
    - drop periods a sentence can't end with ("update the. Pricing", "we should. Ship"),
    - merge wrong splits before words that continue the thought ("today. Or wait" -> "today or wait"),
    - "Honestly. I'm" -> "Honestly, I'm",
    - add a comma at a real pause before a new clause ("Thursday [pause] and then" -> "Thursday, and then"),
    - add a period at a long pause before a typical sentence opener.
    Thresholds come from your voice tune-up (or sensible defaults)."""
    if not words:
        return ""
    p = dict(DEFAULT_PAUSES, **(profile or {}))
    comma_thr = max(p["none"] * 1.4, (p["none"] + p["comma"]) / 2)
    sent_thr = max(comma_thr + 0.2, (p["comma"] + p["sentence"]) / 2)
    toks = [[t.strip(), s, e] for t, s, e in words if t.strip()]
    for i in range(len(toks) - 1):
        w, nxt = toks[i], toks[i + 1]
        core, ncore, end = _core(w[0]), _core(nxt[0]), _trail(w[0])
        gap = nxt[1] - w[2]
        if end in (".", "!") and core in CANT_END:
            w[0] = w[0][: -len(end)]                                  # "the." -> "the"
            nxt[0] = _decap(nxt[0])
        elif end in (".", "!") and ncore in CONTINUES:
            w[0] = w[0][: -len(end)] + ("," if ncore == "which" else "")   # "today. Or wait" -> "today or wait"
            nxt[0] = _decap(nxt[0])
        elif end in (".", "!") and core in OPENERS and i == 0 or (end in (".", "!") and core in OPENERS
                                                                  and _trail(toks[i - 1][0]) in (".", "?", "!")):
            w[0] = w[0][: -len(end)] + ","                            # "Honestly. I'm" -> "Honestly, I'm"
            nxt[0] = _decap(nxt[0])
        elif end == "." and ncore in COMMA_BEFORE - {"so"} and gap < sent_thr:
            w[0] = w[0][:-1] + ","                                    # short pause: one sentence
            nxt[0] = _decap(nxt[0])
        elif end == "" and core not in CANT_END and gap >= comma_thr and ncore in COMMA_BEFORE:
            w[0] = w[0] + ","
        elif end == "" and core not in CANT_END and gap >= sent_thr * 1.3 and ncore in SENTENCE_START:
            w[0] = w[0] + "."
            nxt[0] = nxt[0][:1].upper() + nxt[0][1:]
    return " ".join(t[0] for t in toks)


def _decap(w):
    """Lower-case a word that was only capitalized because of a wrong sentence break (keep 'I', names, acronyms)."""
    c = _core(w)
    if not w[:1].isupper() or c in ("i", "i'm", "i'll", "i've", "i'd") or (len(w) > 1 and w[1:2].isupper()):
        return w
    if c in COMMON or c in DICTIONARY or c in COMMA_BEFORE or c in CONTINUES:
        return w[:1].lower() + w[1:]
    return w
