"""Teach my voice: read a few sentences out loud; Specialized Voice-Text Interpreter learns how YOU say your words.

Hands-free: it notices when you start and stop talking, transcribes exactly like the app does, and if one
of your words comes out wrong ("cooper netties" for Kubernetes) it remembers that spelling for next time
(only when that's safe: real everyday words are never turned into your terms). Nothing you say is saved;
only the learned spellings are added to vocab.txt.
Runs as its own process: VoiceTextInterpreter.exe --train  (exit code 0 = something was learned).
"""
import collections
import math
import threading
import time

import appconfig as ac
import textproc

SAMPLE_RATE = 16000
TEMPLATES = [  # (words before, words after): the words around your term are used to find it in what was heard
    ("I opened", "on my laptop this morning."),
    ("Can you send", "over to me before lunch?"),
    ("We should look at", "again tomorrow."),
    ("Yesterday I fixed", "for the whole team."),
]


def term_present(text, term):
    return textproc._key(term) in textproc._key(text)


class Trainer:
    """The non-UI part (also used by tests): decode one reading of a sentence and learn from it."""

    def __init__(self, app):
        self.app = app            # a dictate.Dictation with the model loaded (LLM not needed)

    def attempt(self, term, template, audio):
        pre, suf = template
        app = self.app
        raw = app._whisper(audio)
        final = app._clean(raw)[0] if raw else ""
        result = {"raw": raw, "final": final, "ok": term_present(final, term), "learned": None}
        if result["ok"] or not raw:
            return result
        span = textproc.heard_term(raw, pre, suf)
        if span and textproc.good_alias(span, term, app.terms):
            ac.add_vocab_aliases(term, [span.lower()])
            app.reload()
            final2 = app._clean(raw)[0]
            result.update(learned=span.lower(), final=final2, ok=term_present(final2, term))
        return result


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
    root.title("Teach my voice - Specialized Voice-Text Interpreter")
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

    state = {"app": None, "trainer": None, "words": [], "i": 0, "tries": 0, "tmpl": 0, "learned": 0,
             "mode": "loading", "paused": False, "include_packs": False}

    # ---------- layout ----------
    top = ttk.Frame(root, padding=(16, 14, 16, 4))
    top.pack(fill="x")
    ttk.Label(top, text="Teach my voice", style="Title.TLabel").pack(anchor="w")
    ttk.Label(top, text="Read each sentence out loud in your normal voice. That's it: it listens, learns, and moves on by itself.",
              style="Sub.TLabel").pack(anchor="w")
    body = ttk.Frame(root, padding=(16, 8, 16, 8))
    body.pack(fill="both", expand=True)
    left = ttk.Frame(body)
    left.pack(side="left", fill="y")
    tree = ttk.Treeview(left, columns=("status",), show="tree headings", height=16, selectmode="browse")
    tree.heading("#0", text="Your words")
    tree.heading("status", text="")
    tree.column("#0", width=190)
    tree.column("status", width=110)
    tree.pack(fill="y", expand=True)
    add_row = ttk.Frame(left)
    add_row.pack(fill="x", pady=(6, 0))
    new_word = tk.StringVar()
    ttk.Entry(add_row, textvariable=new_word, width=20).pack(side="left")
    right = ttk.Frame(body, padding=(18, 0, 0, 0))
    right.pack(side="left", fill="both", expand=True)
    ttk.Label(right, text="Say this:", style="Sub.TLabel").pack(anchor="w")
    sentence = tk.Text(right, height=3, wrap="word", font=("Segoe UI", 17), relief="flat", bg=root.cget("bg"),
                       cursor="arrow", padx=0, pady=4)
    sentence.tag_configure("term", foreground="#5b4bff", font=("Segoe UI Semibold", 17))
    sentence.pack(fill="x")
    meter = tk.Canvas(right, height=8, highlightthickness=0, bg="#e5e5ea")
    meter.pack(fill="x", pady=(6, 4))
    status = ttk.Label(right, style="Big.TLabel")
    status.pack(anchor="w", pady=(6, 2))
    heard = ttk.Label(right, style="Sub.TLabel", wraplength=430, justify="left")
    heard.pack(anchor="w")
    packs_var = tk.BooleanVar(value=False)
    bar = ttk.Frame(root, padding=(16, 4, 16, 14))
    bar.pack(fill="x")

    # ---------- word list ----------
    def build_words():
        personal = textproc.parse_vocab(ac.read_lines("vocab.txt", ac.VOCAB_HEADER))[0]
        words = list(personal)
        if packs_var.get():
            for pack in ac.load_config().get("word_packs") or []:
                for line in ac.read_pack(pack):
                    if "=>" not in line and "|" in line:  # pack words that are known to be tricky
                        t = line.split("|")[0].strip()
                        if t not in words:
                            words.append(t)
        state["words"] = words
        tree.delete(*tree.get_children())
        for w in words:
            tree.insert("", "end", iid=w, text=w, values=("",))

    def mark(word, text):
        if tree.exists(word):
            tree.set(word, "status", text)
            tree.see(word)
            tree.selection_set(word)

    def add_word():
        w = new_word.get().strip()
        if not w:
            return
        ac.add_vocab_aliases(w, [])
        new_word.set("")
        if w not in state["words"]:
            state["words"].insert(state["i"], w)
            tree.insert("", state["i"], iid=w, text=w, values=("",))
        state["tries"] = 0
        show_sentence()

    ttk.Button(add_row, text="Add word", command=add_word).pack(side="left", padx=(6, 0))

    # ---------- sentence flow ----------
    def current():
        if state["i"] >= len(state["words"]):
            return None
        return state["words"][state["i"]]

    def show_sentence():
        term = current()
        sentence.config(state="normal")
        sentence.delete("1.0", "end")
        if term is None:
            sentence.insert("end", "All done!")
            status.config(text=f"Finished. Learned {state['learned']} new way(s) you say your words.")
            heard.config(text="You can close this window. Add more words any time and come back.")
            state["mode"] = "done"
        else:
            pre, suf = TEMPLATES[state["tmpl"] % len(TEMPLATES)]
            sentence.insert("end", pre + " ")
            sentence.insert("end", term, "term")
            sentence.insert("end", " " + suf)
            status.config(text="Listening... start reading whenever you're ready.")
            heard.config(text="")
            mark(term, "now")
            state["mode"] = "listening"
            mic.reset()
        sentence.config(state="disabled")

    def next_sentence(advance_word):
        state["tmpl"] += 1
        if advance_word:
            state["i"] += 1
            state["tries"] = 0
        show_sentence()

    def process(audio):
        state["mode"] = "processing"
        status.config(text="Got it, checking...")
        term = current()
        tmpl = TEMPLATES[state["tmpl"] % len(TEMPLATES)]

        def work():
            try:
                res = state["trainer"].attempt(term, tmpl, audio)
            except Exception as e:
                res = {"raw": "", "final": "", "ok": False, "learned": None, "error": str(e)}
            root.after(0, lambda: done(term, res))

        threading.Thread(target=work, daemon=True).start()

    def done(term, res):
        state["tries"] += 1
        if not res.get("raw"):
            status.config(text="I didn't catch that. Try reading it again.")
            state["tries"] -= 1
            root.after(900, show_sentence)
            return
        heard.config(text=f"Heard: {res['raw']}")
        if res["learned"]:
            state["learned"] += 1
        if res["ok"] and res["learned"]:
            status.config(text=f"Learned: \"{res['learned']}\" means {term}.  One more to confirm...")
            mark(term, "learned")
            root.after(1600, lambda: next_sentence(state["tries"] >= 3))
        elif res["ok"]:
            status.config(text=f"Perfect, it got {term} right.")
            mark(term, "learned" if tree.set(term, "status") == "learned" else "got it")
            root.after(1200, lambda: next_sentence(True))   # right on this try: move on
        else:
            status.config(text=f"It didn't get {term} that time. Let's try another sentence.")
            mark(term, "practicing")
            root.after(1600, lambda: next_sentence(state["tries"] >= 3))

    # ---------- microphone: hands-free start/stop ----------
    class Mic:
        def __init__(self):
            self.chunks = collections.deque()
            self.levels = collections.deque(maxlen=200)
            self.lock = threading.Lock()
            self.level = 0.0
            self.stream = None
            self.reset()

        def start(self):
            cfg = ac.load_config()
            dev = cfg.get("mic_device")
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
            with self.lock:
                self.chunks.append((time.time(), x, db))
                while self.chunks and time.time() - self.chunks[0][0] > 20:
                    self.chunks.popleft()
            self.level = db

        def reset(self):
            self.speaking_since = None
            self.quiet_since = None
            self.started_at = None
            self.armed_at = time.time() + 0.4  # ignore the moment the sentence appears

        def floor(self):
            with self.lock:
                dbs = sorted(c[2] for c in self.chunks if time.time() - c[0] < 4)
            return dbs[len(dbs) // 10] if dbs else -60

        def take(self, t0, t1):
            with self.lock:
                parts = [c[1] for c in self.chunks if t0 <= c[0] <= t1]
            return np.concatenate(parts) if parts else np.zeros(0, dtype="float32")

    mic = Mic()

    def tick():
        try:
            fl = mic.floor()
            lvl = mic.level
            w = meter.winfo_width()
            frac = max(0.0, min(1.0, (lvl + 60) / 50))
            meter.delete("all")
            meter.create_rectangle(0, 0, w * frac, 8, fill="#5b8cff", width=0)
            now = time.time()
            if state["mode"] == "listening" and not state["paused"] and now > mic.armed_at:
                loud = lvl > max(fl + 12, -50)
                if mic.started_at is None:
                    if loud:
                        mic.speaking_since = mic.speaking_since or now
                        if now - mic.speaking_since > 0.12:
                            mic.started_at = mic.speaking_since - 0.4
                            status.config(text="Listening...")
                    else:
                        mic.speaking_since = None
                else:
                    if lvl < fl + 7:
                        mic.quiet_since = mic.quiet_since or now
                    else:
                        mic.quiet_since = None
                    long_enough = now - mic.started_at > 1.2
                    if (mic.quiet_since and now - mic.quiet_since > 0.9 and long_enough) or now - mic.started_at > 14:
                        audio = mic.take(mic.started_at, now)
                        process(audio)
        except Exception as e:
            status.config(text=f"Microphone problem: {e}")
        root.after(30, tick)

    # ---------- buttons ----------
    def toggle_pause():
        state["paused"] = not state["paused"]
        pause_btn.config(text="Resume" if state["paused"] else "Pause")
        status.config(text="Paused." if state["paused"] else "Listening...")
        mic.reset()

    def skip():
        if state["mode"] in ("listening", "processing"):
            if current():
                mark(current(), "skipped")
            next_sentence(True)

    def toggle_packs():
        build_words()
        state["i"] = 0
        show_sentence()

    ttk.Checkbutton(bar, text="Also practice tricky coding words", variable=packs_var,
                    command=toggle_packs).pack(side="left")
    ttk.Button(bar, text="Done", command=root.destroy).pack(side="right")
    ttk.Button(bar, text="Skip word", command=skip).pack(side="right", padx=6)
    pause_btn = ttk.Button(bar, text="Pause", command=toggle_pause)
    pause_btn.pack(side="right")

    # ---------- start ----------
    status.config(text="Loading the speech model (a few seconds)...")
    build_words()

    def load():
        try:
            app = dictate.Dictation()
            app.cfg["llm_enabled"] = False
            app.load_model()
            state["app"], state["trainer"] = app, Trainer(app)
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
        show_sentence()

    threading.Thread(target=load, daemon=True).start()
    root.geometry("820x520")
    root.minsize(760, 480)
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
    return 0 if state["learned"] or state["i"] else 1


if __name__ == "__main__":
    import sys
    sys.exit(run())
