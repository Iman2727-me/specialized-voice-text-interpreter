"""Tune to my voice: read a few short paragraphs (about 2 minutes) the way you really dictate - soft, quick,
mumbled is fine - and Specialized Voice-Text Interpreter adjusts itself to you:

- your words: when one of your terms comes out wrong ("chain lid" for Chainlit), it learns that spelling (only when safe:
  everyday words are never turned into your terms),
- soft speech: it measures how quiet your voice is and makes the speech detector sensitive enough not to drop
  quiet words (without picking up background noise),
- your pauses: how long you pause inside a sentence, at a comma and between sentences, so punctuation follows you.

Nothing you say is saved: the audio is kept in memory only while this window is open. Only the settings above and
the learned spellings are written (config.json and vocab.txt).
Runs as its own process: VoiceTextInterpreter.exe --tune  (exit code 0 = something was saved).
"""
import collections
import difflib
import math
import re
import threading
import time

import appconfig as ac
import textproc

SAMPLE_RATE = 16000

# {Term} = one of your words. Punctuation is where people normally pause; it is used to learn your pauses.
PARAGRAPHS = [
    "Okay, so this morning I pushed the fix to {GitHub}, and then I ran the tests again. The {FastAPI} server was "
    "timing out, because {Uvicorn} was only using one worker. I bumped it up, and now it's fine.",
    "For the AI side, we're testing {Llama} locally with {llama.cpp}, and comparing it with {Gemini} and {Claude}. "
    "Honestly, the small model is fast enough. The tricky part is the {JSON} output, so I added a {Pydantic} model "
    "to check it.",
    "The new service has a {PostgreSQL} database, a {Redis} cache, and a {Docker} image that rebuilds every night. "
    "Before we change the {OAuth} login, I want to check the error rate, and whether a {webhook} makes sense this week.",
    "Can you check the logs for {Cloud Run}? I think the {Firestore} rules are blocking the writes. Also, the "
    "parser should use {PyMuPDF} instead of {PyPDF}, since it's a lot faster.",
    "On the front end, I rebuilt the dashboard in {NiceGUI}, but the old one used {Streamlit}. If that doesn't "
    "work, we can move it to {React Native} with {TypeScript}, and put it on {Netlify}.",
]
PERSONAL_TEMPLATES = [  # your own words that the paragraphs above don't already cover
    "I spent most of the day on {0}, and it's finally working.",
    "Next week, I want to clean up {0} and {1}.",
    "Can you send me the notes on {0}? I need them before the meeting.",
    "We talked about {0} for a while, but we didn't decide anything.",
]

WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'.()/+-]*")


def _norm(w):
    return re.sub(r"[^a-z0-9]", "", w.lower())


def build_paragraphs(personal_terms, limit_extra=2):
    """The fixed paragraphs, plus up to `limit_extra` short ones with your own words that aren't covered yet."""
    paras = list(PARAGRAPHS)
    covered = {_norm(t) for p in paras for t in re.findall(r"\{([^}]+)\}", p)}
    todo = [t for t in personal_terms if _norm(t) not in covered and len(_norm(t)) >= 3]
    k = 0
    while todo and len(paras) < len(PARAGRAPHS) + limit_extra:
        sents = []
        for _ in range(2):
            if not todo:
                break
            tmpl = PERSONAL_TEMPLATES[k % len(PERSONAL_TEMPLATES)]
            k += 1
            need = 2 if "{1}" in tmpl else 1
            if len(todo) < need:
                tmpl, need = PERSONAL_TEMPLATES[0], 1
            sents.append(tmpl.format(*["{" + todo.pop(0) + "}" for _ in range(need)]))
        paras.append(" ".join(sents))
    return paras


def parse_paragraph(p):
    """-> tokens [(text, is_term, trailing_punct)]  e.g. ('GitHub', True, ',')."""
    toks = []
    for m in re.finditer(r"\{([^}]+)\}([,.?!]?)|([^\s{}]+)", p):
        if m.group(1):
            toks.append((m.group(1), True, m.group(2) or ""))
        else:
            w = m.group(3)
            pm = re.search(r"([,.?!;:]+)$", w)
            toks.append((w[: pm.start()] if pm else w, False, pm.group(1)[-1] if pm else ""))
    return toks


def display_text(p):
    return re.sub(r"\{([^}]+)\}", r"\1", p)


def align(ref_toks, heard):
    """Map reference token index -> heard word index (words that match). Terms are matched on their letters."""
    ref_keys = [("\x00" + _norm(t) + "\x00") if is_term else _norm(t) for t, is_term, _ in ref_toks]
    heard_keys = [_norm(w) for w, _, _ in heard]
    sm = difflib.SequenceMatcher(None, ref_keys, heard_keys, autojunk=False)
    mapping = {}
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            mapping[a + k] = b + k
    return mapping


def _percentile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[i]


class Tuner:
    """The non-UI part (also used by tests). Feed it one reading per paragraph, then call finish()."""

    def __init__(self, app):
        self.app = app                      # a dictate.Dictation with the speech model loaded
        self.gaps = {"none": [], "comma": [], "sentence": []}
        self.speech_probs, self.noise_probs, self.levels = [], [], []
        self.readings = []                  # (paragraph, audio) kept in memory only, to measure before/after
        self.learned = []                   # (heard, term)
        self.term_results = []              # (term, right_before)
        self.word_counts = [0, 0]           # words matched, words expected

    # ----- one paragraph -----
    def analyze(self, paragraph, audio):
        app = self.app
        raw, heard = app._whisper_words(audio)
        toks = parse_paragraph(paragraph)
        res = {"raw": raw, "heard_ratio": 0.0, "terms": [], "learned": []}
        if not raw or not heard:
            return res
        mapping = align(toks, heard)
        res["heard_ratio"] = len(mapping) / max(1, len(toks))
        if res["heard_ratio"] < 0.4:
            return res  # too little matched (wrong paragraph, or mostly not heard): don't learn from it
        self.readings.append((paragraph, audio))
        self.word_counts[0] += len(mapping)
        self.word_counts[1] += len(toks)
        final = app._clean(textproc.punctuate_words(heard, app.cfg.get("pause_profile")))[0]

        # 1) pauses: gaps between neighbouring words that were both heard
        for i in range(len(toks) - 1):
            j = mapping.get(i)
            if j is None or mapping.get(i + 1) != j + 1:
                continue
            gap = heard[j + 1][1] - heard[j][2]
            if not (0 <= gap < 3.0):
                continue
            p = toks[i][2]
            self.gaps["comma" if p == "," else "sentence" if p and p in ".?!" else "none"].append(float(gap))

        # 2) your words: what was heard where each term should be
        for i, (term, is_term, _) in enumerate(toks):
            if not is_term:
                continue
            right = textproc._key(term) in textproc._key(final)
            self.term_results.append((term, right))
            item = {"term": term, "right": right, "learned": None}
            res["terms"].append(item)
            if right:
                continue
            prev = [mapping[k] for k in range(max(0, i - 2), i) if k in mapping]
            nxt = [mapping[k] for k in range(i + 1, min(len(toks), i + 3)) if k in mapping]
            if (i > 0 and not prev) or (i < len(toks) - 1 and not nxt):
                continue  # can't locate it reliably
            j0 = prev[-1] + 1 if prev else 0
            j1 = nxt[0] if nxt else len(heard)
            span = [re.sub(r"[^\w'.-]+$", "", heard[j][0].strip()) for j in range(j0, j1)]
            span = [w for w in span if w]
            while len(span) > 1 and span[0].lower() in textproc.ARTICLES:
                span = span[1:]
            while len(span) > 1 and span[-1].lower() in textproc.ARTICLES:
                span = span[:-1]
            if not span or len(span) > 4:
                continue
            alias = " ".join(span).strip(" .,").lower()
            if alias and textproc.good_alias(alias, term, app.terms):
                if ac.add_vocab_aliases(term, [alias]):
                    self.learned.append((alias, term))
                    item["learned"] = alias
                    res["learned"].append((alias, term))
        if res["learned"]:
            app.reload()

        # 3) soft speech: how sure the voice detector is during your words vs. during silence
        try:
            self._measure_vad(audio, heard)
        except Exception as e:
            print(f"voice level measurement skipped: {e}")
        res["final"] = final
        return res

    def _measure_vad(self, audio, heard):
        import numpy as np
        from faster_whisper.vad import get_vad_model
        import dictate
        x = dictate.boost_gain(audio.astype("float32"))  # the app's detector sees level-boosted audio too
        win = 512
        x = np.pad(x, (0, (-len(x)) % win))
        probs = np.asarray(get_vad_model()(x)).reshape(-1)
        t = (np.arange(len(probs)) + 0.5) * win / SAMPLE_RATE
        in_word = np.zeros(len(probs), dtype=bool)
        near_word = np.zeros(len(probs), dtype=bool)
        for _, s, e in heard:
            if e - s > 0.12:
                in_word |= (t > s + 0.04) & (t < e - 0.04)
            near_word |= (t > s - 0.5) & (t < e + 0.5)
        self.speech_probs += [float(p) for p in probs[in_word]]
        self.noise_probs += [float(p) for p in probs[~near_word]]
        rms = []
        for _, s, e in heard:
            seg = audio[int(max(0, s) * SAMPLE_RATE):int(e * SAMPLE_RATE)]
            if len(seg) > 400:
                rms.append(20 * math.log10(float(np.sqrt(np.mean(seg * seg))) + 1e-7))
        self.levels += rms

    # ----- results -----
    def pause_profile(self):
        d = textproc.DEFAULT_PAUSES
        n, c, s = self.gaps["none"], self.gaps["comma"], self.gaps["sentence"]
        if len(n) < 15 or len(c) < 3 or len(s) < 3:
            return None
        learned = {"none": _percentile(n, 0.9), "comma": _percentile(c, 0.5), "sentence": _percentile(s, 0.5)}
        out = {}
        for k in ("none", "comma", "sentence"):
            # reading aloud is a bit smoother than real dictation: blend with the defaults and stay near them
            v = 0.5 * learned[k] + 0.5 * d[k]
            out[k] = round(min(max(v, 0.7 * d[k]), 1.6 * d[k]), 2)
        out["comma"] = max(out["comma"], round(out["none"] + 0.1, 2))
        out["sentence"] = max(out["sentence"], round(out["comma"] + 0.15, 2))
        return out

    def vad_threshold(self, current):
        if len(self.speech_probs) < 200:
            return current
        soft = _percentile(self.speech_probs, 0.10)   # the quietest tenth of your speech
        noise = _percentile(self.noise_probs, 0.95) if len(self.noise_probs) > 50 else 0.05
        want = min(current, soft * 0.9)               # sensitive enough to keep your quiet words
        # ...but not below 0.25 (tested on soft, noisy speech: lower picks up nothing more) and clearly above
        # the background noise in your room
        floor = max(0.25, noise + 0.1)
        return round(min(max(want, floor), 0.5), 2)

    def voice_level(self):
        v = _percentile(self.levels, 0.5)
        return None if v is None else round(float(v), 1)

    def finish(self):
        """Save what was learned. -> summary dict."""
        cfg = self.app.cfg
        updates = {}
        prof = self.pause_profile()
        if prof:
            updates["pause_profile"] = prof
        old_vad = float(cfg.get("vad_threshold", 0.35))
        new_vad = self.vad_threshold(old_vad)
        if abs(new_vad - old_vad) >= 0.01:
            updates["vad_threshold"] = new_vad
        lvl = self.voice_level()
        if lvl is not None and lvl < -38 and not cfg.get("normalize_audio", True):
            updates["normalize_audio"] = True   # very soft voice: always boost
        updates["voice_tuned"] = time.strftime("%Y-%m-%d")
        ac.save_config(updates)
        self.app.reload()
        before = sum(1 for _, r in self.term_results if r)
        after, words_after = self._recheck()
        return {"updates": updates, "old_vad": old_vad, "learned": list(self.learned),
                "terms_total": len(self.term_results), "terms_before": before, "terms_after": after,
                "words_heard": self.word_counts, "words_after": words_after, "voice_db": lvl}

    def _recheck(self):
        """Decode your readings again with the new settings (in memory) and count your words that come out right."""
        right, matched, total = 0, 0, 0
        for paragraph, audio in self.readings:
            raw, heard = self.app._whisper_words(audio)
            final = self.app._clean(textproc.punctuate_words(heard, self.app.cfg.get("pause_profile")))[0] if raw else ""
            toks = parse_paragraph(paragraph)
            right += sum(1 for t, is_term, _ in toks if is_term and textproc._key(t) in textproc._key(final))
            matched += len(align(toks, heard)) if heard else 0
            total += len(toks)
        return right, [matched, total]

    def forget_audio(self):
        self.readings.clear()


# ---------- the window ----------
def run():
    import ctypes
    import tkinter as tk
    from tkinter import ttk
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    import numpy as np
    import sounddevice as sd
    import dictate
    dictate.np, dictate.sd = np, sd

    root = tk.Tk()
    root.title("Tune to my voice - Specialized Voice-Text Interpreter")
    if (ac.APP_DIR / "app.ico").exists():
        try:
            root.iconbitmap(str(ac.APP_DIR / "app.ico"))
        except Exception:
            pass
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 14))
    style.configure("Sub.TLabel", foreground="#6e6e73")
    style.configure("Big.TLabel", font=("Segoe UI", 11))

    personal = textproc.parse_vocab(ac.read_lines("vocab.txt", ac.VOCAB_HEADER))[0]
    paras = build_paragraphs(personal)
    state = {"i": 0, "tries": 0, "mode": "loading", "tuner": None, "saved": False, "paused": False}

    top = ttk.Frame(root, padding=(18, 14, 18, 4))
    top.pack(fill="x")
    ttk.Label(top, text="Tune to my voice", style="Title.TLabel").pack(anchor="w")
    ttk.Label(top, text="Read each paragraph out loud the way you really dictate: your normal soft voice, mumbling "
                        "is fine. Pause where you'd naturally pause. It moves on by itself (about 2 minutes).",
              style="Sub.TLabel", wraplength=720, justify="left").pack(anchor="w")
    body = ttk.Frame(root, padding=(18, 8, 18, 4))
    body.pack(fill="both", expand=True)
    progress = ttk.Label(body, style="Sub.TLabel")
    progress.pack(anchor="w")
    text = tk.Text(body, height=6, wrap="word", font=("Segoe UI", 15), relief="flat", bg=root.cget("bg"),
                   cursor="arrow", padx=0, pady=6, spacing2=4)
    text.tag_configure("term", foreground="#5b4bff", font=("Segoe UI Semibold", 15))
    text.pack(fill="x")
    meter = tk.Canvas(body, height=8, highlightthickness=0, bg="#e5e5ea")
    meter.pack(fill="x", pady=(6, 4))
    status = ttk.Label(body, style="Big.TLabel")
    status.pack(anchor="w", pady=(6, 2))
    detail = ttk.Label(body, style="Sub.TLabel", wraplength=720, justify="left")
    detail.pack(anchor="w")
    bar = ttk.Frame(root, padding=(18, 4, 18, 14))
    bar.pack(fill="x")

    def show():
        text.config(state="normal")
        text.delete("1.0", "end")
        if state["i"] >= len(paras):
            text.config(state="disabled")
            return finish()
        progress.config(text=f"Paragraph {state['i'] + 1} of {len(paras)}")
        for t, is_term, p in parse_paragraph(paras[state["i"]]):
            text.insert("end", t, "term" if is_term else ())
            text.insert("end", p + " ")
        text.config(state="disabled")
        status.config(text="Listening... start reading whenever you're ready.")
        state["mode"] = "listening"
        mic.reset()

    def process(audio):
        state["mode"] = "processing"
        status.config(text="Got it, checking...")
        para = paras[state["i"]]

        def work():
            try:
                res = state["tuner"].analyze(para, audio)
            except Exception as e:
                res = {"raw": "", "heard_ratio": 0, "terms": [], "learned": [], "error": str(e)}
            root.after(0, lambda: done(res))

        threading.Thread(target=work, daemon=True).start()

    def done(res):
        if res.get("error"):
            status.config(text=f"Something went wrong: {res['error']}")
        if res["heard_ratio"] < 0.4:
            state["tries"] += 1
            if state["tries"] >= 3:
                status.config(text="Skipping this one.")
                return root.after(1200, advance)
            status.config(text="I didn't catch enough of that. Try that paragraph again (a bit closer to the mic helps).")
            detail.config(text=f"Heard: {res['raw']}" if res["raw"] else "")
            return root.after(1800, show)
        got = [t["term"] for t in res["terms"] if t["right"]]
        missed = [t["term"] for t in res["terms"] if not t["right"]]
        msg = f"Got {len(got)} of {len(res['terms'])} of your words."
        if res["learned"]:
            msg += "  Learned: " + ", ".join(f"\"{a}\" = {t}" for a, t in res["learned"])
        status.config(text=msg)
        detail.config(text=f"Heard: {res.get('final') or res['raw']}" + (f"\nMissed: {', '.join(missed)}" if missed else ""))
        root.after(2600, advance)

    def advance():
        state["i"] += 1
        state["tries"] = 0
        show()

    def finish():
        state["mode"] = "done"
        progress.config(text="")
        status.config(text="Saving your voice settings...")
        detail.config(text="")
        tuner = state["tuner"]
        if not tuner or not tuner.readings:
            status.config(text="Nothing was read, so nothing changed.")
            return

        def work():
            try:
                s = tuner.finish()
            except Exception as e:
                s = {"error": str(e)}
            tuner.forget_audio()
            root.after(0, lambda: summary(s))

        threading.Thread(target=work, daemon=True).start()

    def summary(s):
        text.config(state="normal")
        text.delete("1.0", "end")
        text.insert("end", "All tuned.")
        text.config(state="disabled")
        if s.get("error"):
            status.config(text=f"Couldn't save: {s['error']}")
            return
        state["saved"] = True
        lines = []
        if s["terms_total"]:
            lines.append(f"Your words: {s['terms_before']} of {s['terms_total']} right before, "
                         f"{s['terms_after']} of {s['terms_total']} right now.")
        if s["learned"]:
            lines.append("New spellings learned: " + ", ".join(f"\"{a}\" = {t}" for a, t in s["learned"][:12])
                         + (" ..." if len(s["learned"]) > 12 else ""))
        u = s["updates"]
        if "vad_threshold" in u:
            softer = u["vad_threshold"] < s["old_vad"]
            lines.append(f"Soft speech: {'more' if softer else 'less'} sensitive "
                         f"({s['old_vad']:.2f} -> {u['vad_threshold']:.2f}), so it "
                         + ("keeps your quiet words." if softer else "ignores background noise better."))
        else:
            lines.append("Soft speech: the current sensitivity already fits your voice.")
        if "pause_profile" in u:
            p = u["pause_profile"]
            lines.append(f"Your pauses: comma at about {p['comma']:.2f}s, new sentence at about {p['sentence']:.2f}s.")
        status.config(text="Done. These settings are saved and used right away.")
        detail.config(text="\n".join(lines) + "\n\nThe recordings were only in memory and are gone now.")

    # ---------- microphone: hands-free start/stop ----------
    class Mic:
        def __init__(self):
            self.chunks = collections.deque()
            self.lock = threading.Lock()
            self.level = -90.0
            self.stream = None
            self.reset()

        def start(self):
            dev = ac.load_config().get("mic_device")
            index = None
            if dev:
                for i, d in enumerate(sd.query_devices()):
                    if d["max_input_channels"] > 0 and str(dev).lower() in d["name"].lower():
                        index = i
                        break
            self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=index,
                                         callback=self.cb)
            self.stream.start()

        def cb(self, indata, frames, t, status_):
            x = indata[:, 0].copy()
            db = 20 * math.log10(float(np.sqrt(np.mean(x * x))) + 1e-7)
            now = time.time()
            with self.lock:
                self.chunks.append((now, x, db))
                while self.chunks and now - self.chunks[0][0] > 75:
                    self.chunks.popleft()
            self.level = db

        def reset(self):
            self.speaking_since = None
            self.quiet_since = None
            self.started_at = None
            self.armed_at = time.time() + 0.5

        def floor(self):
            with self.lock:
                dbs = sorted(c[2] for c in self.chunks if time.time() - c[0] < 5)
            return dbs[len(dbs) // 10] if dbs else -60

        def take(self, t0, t1):
            with self.lock:
                parts = [c[1] for c in self.chunks if t0 <= c[0] <= t1]
            return np.concatenate(parts) if parts else np.zeros(0, dtype="float32")

    mic = Mic()

    def stop_now():
        if state["mode"] == "listening" and mic.started_at is not None:
            process(mic.take(mic.started_at, time.time()))

    def tick():
        try:
            fl, lvl, now = mic.floor(), mic.level, time.time()
            w = meter.winfo_width()
            meter.delete("all")
            meter.create_rectangle(0, 0, w * max(0.0, min(1.0, (lvl + 65) / 50)), 8, fill="#5b8cff", width=0)
            if state["mode"] == "listening" and not state["paused"] and now > mic.armed_at:
                if mic.started_at is None:
                    if lvl > max(fl + 9, -58):     # soft voices count: only a little above the room's noise
                        mic.speaking_since = mic.speaking_since or now
                        if now - mic.speaking_since > 0.15:
                            mic.started_at = mic.speaking_since - 0.5
                            status.config(text="Listening... (it moves on when you stop for a couple of seconds)")
                    else:
                        mic.speaking_since = None
                else:
                    if lvl < fl + 5:
                        mic.quiet_since = mic.quiet_since or now
                    else:
                        mic.quiet_since = None
                    length = now - mic.started_at
                    if (mic.quiet_since and now - mic.quiet_since > 2.0 and length > 4) or length > 60:
                        process(mic.take(mic.started_at, now))
        except Exception as e:
            status.config(text=f"Microphone problem: {e}")
        root.after(30, tick)

    def toggle_pause():
        state["paused"] = not state["paused"]
        pause_btn.config(text="Resume" if state["paused"] else "Pause")
        status.config(text="Paused." if state["paused"] else "Listening...")
        mic.reset()

    def skip():
        if state["mode"] == "listening":
            advance()

    ttk.Button(bar, text="Close", command=root.destroy).pack(side="right")
    ttk.Button(bar, text="Skip paragraph", command=skip).pack(side="right", padx=6)
    pause_btn = ttk.Button(bar, text="Pause", command=toggle_pause)
    pause_btn.pack(side="right")
    ttk.Button(bar, text="I'm done reading", command=stop_now).pack(side="left")

    status.config(text="Loading the speech model (a few seconds)...")

    def load():
        try:
            app = dictate.Dictation()
            app.cfg["llm_enabled"] = False  # faster; the tune-up only needs the speech model and your word rules
            app.load_model()
            state["tuner"] = Tuner(app)
            root.after(0, ready)
        except Exception as e:
            err = str(e)
            root.after(0, lambda: status.config(text=f"Couldn't load the speech model: {err}"))

    def ready():
        try:
            mic.start()
        except Exception as e:
            status.config(text=f"Can't open the microphone: {e}")
            return
        show()

    threading.Thread(target=load, daemon=True).start()
    root.geometry("800x470")
    root.minsize(720, 430)
    root.lift()
    root.attributes("-topmost", True)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.after(30, tick)
    root.mainloop()
    try:
        if mic.stream:
            mic.stream.close()
    except Exception:
        pass
    if state["tuner"]:
        state["tuner"].forget_audio()
    return 0 if state["saved"] or (state["tuner"] and state["tuner"].learned) else 1


if __name__ == "__main__":
    import sys
    sys.exit(run())
