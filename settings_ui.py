"""Specialized Voice-Text Interpreter Settings window. Runs as its own process (VoiceTextInterpreter.exe --settings); exit code 0 = saved."""
import ctypes
import os
import sys
import time

import appconfig as ac
import keys

PRETTY = {
    "mouse5": "Mouse 5 (forward side button)", "mouse4": "Mouse 4 (back side button)",
    "mouse3": "Middle mouse button", "": "(none)",
}
HOTKEY_CHOICES = ["mouse5", "mouse4", "mouse3", "ctrl+shift+space", "right ctrl", "right alt", "f9", "f8",
                  "ctrl+alt+space", "ctrl+alt+d", "ctrl+alt+f", "esc", ""]
MODES = {"toggle": "Press to start, press again to stop", "hold": "Hold to talk, release to stop"}
PASTE = {"clipboard": "Paste it (fast, recommended)", "type": "Type it out (for apps that block pasting)"}
ACCURACY = {1: "Fastest", 3: "Balanced (recommended)", 5: "Most accurate (slower)"}

# keys we can record: every code in keys.VK, named by its first (preferred) name
_CODE_NAME = {}
for _name, _code in keys.VK.items():
    _CODE_NAME.setdefault(_code, _name)
_SIDED = {0xA0: "shift", 0xA1: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 0xA4: "alt", 0xA5: "alt", 0x5C: "windows"}
_GENERIC_MODS = {0x10: "shift", 0x11: "ctrl", 0x12: "alt", 0x5B: "windows"}
_ORDER = {"ctrl": 0, "alt": 1, "shift": 2, "windows": 3}


def pretty(hk):
    hk = (hk or "").strip().lower()
    if hk in PRETTY:
        return PRETTY[hk]
    return " + ".join(p.strip().title() if len(p.strip()) > 1 else p.strip().upper() for p in hk.split("+"))


def combo_from_codes(codes):
    """Turn the set of virtual-key codes that were held into a hotkey string like 'ctrl+shift+space'."""
    mods, others = set(), []
    sided = [c for c in codes if c in _SIDED]
    for c in codes:
        if c in _GENERIC_MODS:
            mods.add(_GENERIC_MODS[c])
        elif c in _SIDED:
            mods.add(_SIDED[c])
        else:
            others.append(_CODE_NAME.get(c))
    others = [o for o in others if o]
    if not others and len(mods) == 1 and len(sided) == 1:  # a single modifier on its own: keep the side
        return _CODE_NAME[sided[0]]
    return "+".join(sorted(mods, key=_ORDER.get) + sorted(set(others)))


def run():
    import tkinter as tk
    from tkinter import messagebox, ttk
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    cfg = ac.load_config()
    root = tk.Tk()
    root.title("Specialized Voice-Text Interpreter Settings")
    ico = ac.APP_DIR / "app.ico"
    if ico.exists():
        try:
            root.iconbitmap(str(ico))
        except Exception:
            pass
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 15))
    style.configure("Sub.TLabel", foreground="#6e6e73")
    style.configure("Hint.TLabel", foreground="#6e6e73", font=("Segoe UI", 8))
    root.minsize(640, 560)
    saved = {"ok": False}
    v = {}  # tk variables by config key

    # ---------- header ----------
    head = ttk.Frame(root, padding=(16, 14, 16, 6))
    head.pack(fill="x")
    try:
        from PIL import ImageTk
        import icons
        logo = ImageTk.PhotoImage(icons.draw_icon(44))
        ttk.Label(head, image=logo).pack(side="left", padx=(0, 12))
        root._logo = logo
    except Exception:
        pass
    titles = ttk.Frame(head)
    titles.pack(side="left", fill="x")
    ttk.Label(titles, text="Specialized Voice-Text Interpreter", style="Title.TLabel").pack(anchor="w")
    ttk.Label(titles, text="Private voice typing. Everything stays on this computer.", style="Sub.TLabel").pack(anchor="w")

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=14, pady=8)

    def tab(title):
        f = ttk.Frame(nb, padding=16)
        nb.add(f, text=title)
        return f

    def check(parent, key, text, hint=None):
        v[key] = tk.BooleanVar(value=bool(cfg.get(key)))
        ttk.Checkbutton(parent, text=text, variable=v[key]).pack(anchor="w", pady=(6, 0))
        if hint:
            ttk.Label(parent, text=hint, style="Hint.TLabel").pack(anchor="w", padx=(24, 0))

    # ---------- General ----------
    g = tab("General")
    check(g, "start_active", "Turn voice typing ON as soon as it opens",
          "When off, it ignores your shortcut until you turn it on (tray icon, widget, or the on/off shortcut).")
    check(g, "widget", "Show the floating sound-wave widget while voice typing is on",
          "Drag it anywhere. Click it to start/stop, right-click for options.")
    check(g, "llm_enabled", "Smart cleanup with the local AI model",
          "Fixes punctuation, \"no wait\" corrections and your vocabulary. Runs on this PC.")
    check(g, "sounds", "Play a short sound when recording starts and stops")
    gpu_ready = (ac.APP_DIR / "models" / "large-v3-turbo" / "model.bin").exists() and (ac.APP_DIR / "gpu").exists()
    check(g, "use_gpu", "Use my NVIDIA graphics card for speech (much better with mumbling and fast talk)",
          "GPU upgrade installed on this PC." if gpu_ready else
          "GPU upgrade not installed here (scripts\\get_gpu.ps1). Without an NVIDIA GPU it uses the regular model.")
    v["_startup"] = tk.BooleanVar(value=ac.start_with_windows_enabled())
    ttk.Checkbutton(g, text="Start the app when I sign in to Windows", variable=v["_startup"]).pack(anchor="w", pady=(6, 0))
    ttk.Label(g, text="Off by default. You can always start it from the desktop icon.", style="Hint.TLabel").pack(anchor="w", padx=(24, 0))

    row = ttk.Frame(g)
    row.pack(fill="x", pady=(18, 0))
    sc_status = ttk.Label(row, style="Sub.TLabel")

    def refresh_sc():
        sc_status.config(text="On your desktop" if ac.desktop_shortcut_path().exists() else "")

    def make_sc():
        try:
            ac.create_desktop_shortcut()
            refresh_sc()
        except Exception as e:
            messagebox.showerror("Specialized Voice-Text Interpreter", f"Couldn't create the shortcut:\n{e}", parent=root)

    ttk.Button(row, text="Create desktop shortcut", command=make_sc).pack(side="left")
    sc_status.pack(side="left", padx=10)
    refresh_sc()
    row2 = ttk.Frame(g)
    row2.pack(fill="x", pady=(8, 0))

    def reset_widget():
        v["_reset_widget"] = True
        reset_lbl.config(text="Widget goes back to the top of the screen when you save.")

    ttk.Button(row2, text="Reset widget position", command=reset_widget).pack(side="left")
    reset_lbl = ttk.Label(row2, style="Sub.TLabel")
    reset_lbl.pack(side="left", padx=10)

    # ---------- Shortcuts ----------
    s = tab("Shortcuts")
    s.columnconfigure(1, weight=1)
    recording_btn = {"active": None}

    def hotkey_row(r, label, key, mode_key=None, hint=None):
        ttk.Label(s, text=label).grid(row=r, column=0, sticky="w", pady=(10, 0), padx=(0, 10))
        v[key] = tk.StringVar(value=cfg.get(key) or "")
        cb = ttk.Combobox(s, textvariable=v[key], values=HOTKEY_CHOICES, width=22)
        cb.grid(row=r, column=1, sticky="w", pady=(10, 0))
        nice = ttk.Label(s, style="Sub.TLabel", width=30)
        nice.grid(row=r + 1, column=1, sticky="w")
        v[key].trace_add("write", lambda *a: nice.config(text=pretty(v[key].get())))
        nice.config(text=pretty(v[key].get()))
        btn = ttk.Button(s, text="Record", width=9)
        btn.grid(row=r, column=2, sticky="w", pady=(10, 0), padx=(8, 0))
        btn.config(command=lambda: record(v[key], btn))
        if mode_key:
            v[mode_key] = tk.StringVar(value=MODES.get(cfg.get(mode_key) or "toggle"))
            ttk.Combobox(s, textvariable=v[mode_key], values=list(MODES.values()), state="readonly",
                         width=32).grid(row=r, column=3, sticky="w", pady=(10, 0), padx=(8, 0))
        if hint:
            ttk.Label(s, text=hint, style="Hint.TLabel").grid(row=r + 1, column=3, sticky="w", padx=(8, 0))

    def record(var, btn):
        if recording_btn["active"]:
            return
        recording_btn["active"] = btn
        btn.config(text="Press...")
        state = {"seen": set(), "started": False, "t0": time.time()}
        codes = sorted(set(_CODE_NAME) | set(_SIDED))
        gaks = ctypes.windll.user32.GetAsyncKeyState
        for c in codes:
            gaks(c)  # clear the "pressed since last call" bit

        def poll():
            down = {c for c in codes if gaks(c) & 0x8000}
            if down:
                state["started"] = True
                state["seen"] |= down
            elif state["started"]:
                var.set(combo_from_codes(state["seen"]))
                return done()
            if time.time() - state["t0"] > 8:
                return done()
            root.after(15, poll)

        def done():
            btn.config(text="Record")
            recording_btn["active"] = None

        root.after(150, poll)

    hotkey_row(0, "Start / stop dictation", "hotkey", "mode")
    hotkey_row(2, "Second shortcut (optional)", "hotkey2", "mode2")
    hotkey_row(4, "Turn voice typing on / off", "toggle_hotkey")
    hotkey_row(6, "Fix & teach selected text", "fix_hotkey")
    hotkey_row(8, "Cancel a recording", "cancel_key")
    ttk.Label(s, text="Click Record, then press the key, key combination or mouse button you want.\n"
                      "Avoid Alt+Space (Windows uses it). Leave the second shortcut empty to turn it off.",
              style="Hint.TLabel", justify="left").grid(row=10, column=0, columnspan=4, sticky="w", pady=(18, 0))

    # ---------- Microphone ----------
    m = tab("Microphone")
    devices = ["System default"]
    try:
        import sounddevice as sd
        default_in = sd.default.device[0]
        hostapi = sd.query_devices(default_in)["hostapi"] if default_in is not None and default_in >= 0 else 0
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and d["hostapi"] == hostapi and d["name"] not in devices:
                devices.append(d["name"])
    except Exception:
        sd = None
    ttk.Label(m, text="Microphone").pack(anchor="w")
    v["mic_device"] = tk.StringVar(value=cfg.get("mic_device") or "System default")
    mic_cb = ttk.Combobox(m, textvariable=v["mic_device"], values=devices, state="readonly", width=48)
    mic_cb.pack(anchor="w", pady=(4, 0))
    ttk.Label(m, text="Talk to test it:").pack(anchor="w", pady=(14, 2))
    meter = ttk.Progressbar(m, length=360, maximum=100)
    meter.pack(anchor="w")
    meter_state = {"level": 0.0, "stream": None, "device": None}

    def open_meter(*_):
        if sd is None:
            return
        try:
            if meter_state["stream"]:
                meter_state["stream"].close()
        except Exception:
            pass
        name = v["mic_device"].get()
        dev = None
        if name != "System default":
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0 and d["name"] == name:
                    dev = i
                    break

        def cb(indata, frames, t, status):
            import math
            rms = float((indata[:, 0] ** 2).mean()) ** 0.5
            meter_state["level"] = max(0.0, min(1.0, (20 * math.log10(rms + 1e-6) + 55) / 40))

        try:
            meter_state["stream"] = sd.InputStream(samplerate=16000, channels=1, dtype="float32", device=dev, callback=cb)
            meter_state["stream"].start()
        except Exception as e:
            meter_state["stream"] = None
            mic_err.config(text=f"Can't open this microphone: {e}")
            return
        mic_err.config(text="")

    def tick_meter():
        meter["value"] = meter_state["level"] * 100
        meter_state["level"] *= 0.85
        root.after(50, tick_meter)

    mic_err = ttk.Label(m, foreground="#d70015")
    mic_err.pack(anchor="w", pady=(4, 0))
    mic_cb.bind("<<ComboboxSelected>>", open_meter)
    nb.bind("<<NotebookTabChanged>>", lambda e: open_meter() if nb.index("current") == 2 and not meter_state["stream"] else None)
    tick_meter()

    check(m, "normalize_audio", "Boost quiet or mumbled speech")
    ttk.Label(m, text="Voice detection").pack(anchor="w", pady=(16, 0))
    v["vad_threshold"] = tk.DoubleVar(value=float(cfg.get("vad_threshold", 0.35)))
    sens = ttk.Frame(m)
    sens.pack(anchor="w", fill="x")
    ttk.Label(sens, text="Hears soft speech", style="Hint.TLabel").pack(side="left")
    ttk.Scale(sens, from_=0.1, to=0.6, variable=v["vad_threshold"], length=240).pack(side="left", padx=8)
    ttk.Label(sens, text="Ignores background noise", style="Hint.TLabel").pack(side="left")

    # ---------- Vocabulary ----------
    vb = tab("Vocabulary")
    vb.columnconfigure(0, weight=1)
    vb.columnconfigure(1, weight=1)
    vb.rowconfigure(1, weight=1)

    def editor(col, title, hint, filename, header):
        ttk.Label(vb, text=title, font=("Segoe UI Semibold", 10)).grid(row=0, column=col, sticky="w", padx=(0 if col == 0 else 8, 0))
        frame = ttk.Frame(vb)
        frame.grid(row=1, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0), pady=(4, 0))
        txt = tk.Text(frame, wrap="none", font=("Consolas", 10), undo=True, height=14, width=30, relief="solid", bd=1)
        sb = ttk.Scrollbar(frame, command=txt.yview)
        txt.config(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        txt.insert("1.0", ac.read_text(filename, header))
        ttk.Label(vb, text=hint, style="Hint.TLabel", justify="left", wraplength=270).grid(row=2, column=col, sticky="w", pady=(6, 0))
        return txt

    packs_row = ttk.Frame(vb)
    packs_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))
    ttk.Label(packs_row, text="Built-in word lists:").pack(side="left")
    current_packs = set(cfg.get("word_packs") or [])
    for key, label in (("coding", "Coding & software"),):
        v["_pack_" + key] = tk.BooleanVar(value=key in current_packs)
        ttk.Checkbutton(packs_row, text=label, variable=v["_pack_" + key]).pack(side="left", padx=(10, 0))

    def teach(flag="--train"):
        import subprocess
        cmd = [sys.executable, flag] if getattr(sys, "frozen", False) \
            else [sys.executable, str(ac.APP_DIR / "dictate.py"), flag]
        root.withdraw()
        try:
            subprocess.run(cmd, creationflags=0x08000000)
        finally:
            vocab_txt.delete("1.0", "end")  # training adds spellings: show them (and never save over them)
            vocab_txt.insert("1.0", ac.read_text("vocab.txt", ac.VOCAB_HEADER))
            fresh = ac.load_config()      # the tune-up may have changed the voice sensitivity
            v["vad_threshold"].set(float(fresh.get("vad_threshold", 0.35)))
            root.deiconify()
            root.lift()

    teach_row = ttk.Frame(vb)
    teach_row.grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))
    ttk.Button(teach_row, text="Tune to my voice (2 min)...", command=lambda: teach("--tune")).pack(side="left")
    ttk.Button(teach_row, text="Practice single words...", command=teach).pack(side="left", padx=(6, 0))
    tuned = cfg.get("voice_tuned")
    ttk.Label(teach_row, text=(f"Last tuned {tuned}." if tuned else "Read a few paragraphs softly, the way you talk; "
                               "it learns your mumbles, soft voice and pauses."),
              style="Hint.TLabel").pack(side="left", padx=10)

    about_row = ttk.Frame(vb)
    about_row.grid(row=5, column=0, columnspan=2, sticky="we", pady=(10, 0))
    ttk.Label(about_row, text="What I usually talk about:").pack(side="left")
    v["about_me"] = tk.StringVar(value=cfg.get("about_me") or "")
    ttk.Entry(about_row, textvariable=v["about_me"], width=62).pack(side="left", padx=(8, 0), fill="x", expand=True)
    ttk.Label(vb, text="e.g. \"I build web apps and data pipelines in Python.\" "
                       "Helps it pick the right words. Stays on this PC.",
              style="Hint.TLabel", wraplength=560, justify="left").grid(row=6, column=0, columnspan=2, sticky="w")

    vocab_txt = editor(0, "Your words", "One per line: names, jargon, products.\nAdd what it mishears after |, e.g.\nkubectl | cube control",
                       "vocab.txt", ac.VOCAB_HEADER)
    repl_txt = editor(1, "Always replace", "what it wrote => what you want\ne.g.  cube control => kubectl\n(learned fixes are kept separately)",
                      "replacements.txt", ac.REPL_HEADER)

    # ---------- Advanced ----------
    a = tab("Advanced")
    ttk.Label(a, text="How text is inserted").pack(anchor="w")
    v["paste_method"] = tk.StringVar(value=PASTE.get(cfg.get("paste_method"), PASTE["clipboard"]))
    ttk.Combobox(a, textvariable=v["paste_method"], values=list(PASTE.values()), state="readonly", width=44).pack(anchor="w", pady=(4, 8))
    ttk.Label(a, text="Recognition").pack(anchor="w")
    v["beam_size"] = tk.StringVar(value=ACCURACY.get(int(cfg.get("beam_size", 3)), ACCURACY[3]))
    ttk.Combobox(a, textvariable=v["beam_size"], values=list(ACCURACY.values()), state="readonly", width=44).pack(anchor="w", pady=(4, 8))
    check(a, "end_punctuation", "Add a period or question mark at the end of sentences")
    check(a, "trailing_space", "End every dictation with a space (so the next one doesn't run into it)")
    check(a, "verbatim", "Keep my exact words (only fix punctuation, capitals and misheard terms)",
          "Recommended. Turn off to let the cleanup also smooth out wording.")
    check(a, "remove_fillers", "Remove filler words (um, uh, hmm) and stutters")
    check(a, "filler_strong", "Also remove \"so,\" \"you know,\" \"like,\" \"I mean,\" when they're just filler")
    check(a, "self_corrections", "When I say \"no wait\", keep only the corrected part")
    check(a, "voice_commands", "Voice commands: \"new line\", \"new paragraph\", \"scratch that\"")
    check(a, "keep_on_clipboard", "Keep my last dictation on the clipboard for 10 minutes, then wipe it",
          "Handy if you weren't in a text box. It's hidden from Windows clipboard history and cloud sync.")
    check(a, "keep_history", "Save a history file of everything I dictate",
          "Off (recommended): no record of what you say is kept on disk.")
    ttk.Label(a, text="Your writing style (a sentence or two that sounds like you)").pack(anchor="w", pady=(12, 0))
    v["style_prompt"] = tk.StringVar(value=cfg.get("style_prompt") or "")
    ttk.Entry(a, textvariable=v["style_prompt"], width=70).pack(anchor="w", pady=(4, 0))
    nums = ttk.Frame(a)
    nums.pack(anchor="w", pady=(12, 0))
    ttk.Label(nums, text="Use the AI cleanup for dictations of at least").pack(side="left")
    v["llm_min_words"] = tk.IntVar(value=int(cfg.get("llm_min_words", 5)))
    ttk.Spinbox(nums, from_=1, to=50, textvariable=v["llm_min_words"], width=4).pack(side="left", padx=6)
    ttk.Label(nums, text="words").pack(side="left")

    # ---------- buttons ----------
    bar = ttk.Frame(root, padding=(14, 0, 14, 14))
    bar.pack(fill="x")
    ttk.Button(bar, text="Open app folder", command=lambda: os.startfile(ac.APP_DIR)).pack(side="left")

    def save():
        upd = {}
        for k in ("start_active", "widget", "llm_enabled", "sounds", "use_gpu", "normalize_audio", "end_punctuation", "trailing_space",
                  "remove_fillers", "filler_strong", "self_corrections", "verbatim", "voice_commands", "keep_history",
                  "keep_on_clipboard"):
            upd[k] = bool(v[k].get())
        for k in ("hotkey", "hotkey2", "toggle_hotkey", "fix_hotkey", "cancel_key"):
            hk = v[k].get().strip().lower().replace(" + ", "+")
            if k in ("hotkey", "fix_hotkey", "cancel_key") and not hk:
                messagebox.showerror("Specialized Voice-Text Interpreter", f"'{k}' can't be empty.", parent=root)
                return
            try:
                for part in filter(None, hk.split("+")):
                    keys.vk_of(part)
            except ValueError as e:
                messagebox.showerror("Specialized Voice-Text Interpreter", str(e), parent=root)
                return
            upd[k] = hk or None
        inv_modes = {txt: key for key, txt in MODES.items()}
        upd["mode"] = inv_modes.get(v["mode"].get(), "toggle")
        upd["mode2"] = inv_modes.get(v["mode2"].get(), "hold")
        mic = v["mic_device"].get()
        upd["mic_device"] = None if mic == "System default" else mic
        upd["vad_threshold"] = round(float(v["vad_threshold"].get()), 2)
        upd["paste_method"] = {txt: key for key, txt in PASTE.items()}.get(v["paste_method"].get(), "clipboard")
        upd["beam_size"] = {txt: key for key, txt in ACCURACY.items()}.get(v["beam_size"].get(), 3)
        upd["style_prompt"] = v["style_prompt"].get().strip()
        upd["about_me"] = v["about_me"].get().strip()[:300]
        try:
            upd["llm_min_words"] = max(1, int(v["llm_min_words"].get()))
        except Exception:
            pass
        upd["word_packs"] = [k for k in ("coding",) if v["_pack_" + k].get()]
        if v.get("_reset_widget"):
            upd["widget_pos"] = None
        try:
            ac.save_config(upd)
            ac.write_text("vocab.txt", vocab_txt.get("1.0", "end-1c"))
            ac.write_text("replacements.txt", repl_txt.get("1.0", "end-1c"))
            if v["_startup"].get() != ac.start_with_windows_enabled():
                ac.set_start_with_windows(v["_startup"].get())
        except Exception as e:
            messagebox.showerror("Specialized Voice-Text Interpreter", f"Couldn't save settings:\n{e}", parent=root)
            return
        saved["ok"] = True
        close()

    def close():
        try:
            if meter_state["stream"]:
                meter_state["stream"].close()
        except Exception:
            pass
        root.destroy()

    ttk.Button(bar, text="Save", command=save).pack(side="right")
    ttk.Button(bar, text="Cancel", command=close).pack(side="right", padx=8)
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", lambda e: close())

    root.update_idletasks()
    w, h = max(680, root.winfo_reqwidth()), max(600, root.winfo_reqheight())
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 3}")
    root.lift()
    root.attributes("-topmost", True)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()
    return 0 if saved["ok"] else 1


if __name__ == "__main__":
    sys.exit(run())
