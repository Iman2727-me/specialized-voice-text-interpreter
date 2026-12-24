"""Specialized Voice-Text Interpreter: press a hotkey, speak, and the text is typed at your cursor. Fully offline.

Speech recognition runs locally with faster-whisper; an optional small local LLM fixes punctuation.
Customize by editing vocab.txt / replacements.txt / config.json, in Settings, or just
select a wrong word anywhere, press the Fix hotkey, correct it, and the app learns the fix.
"""
import ctypes
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

# Hard guarantee that nothing tries to reach the network.
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).absolute().parent
sys.path.insert(0, str(APP_DIR))

# pythonw / windowed exe have no console: send output to a log file instead.
if sys.stdout is None or sys.stderr is None:
    try:
        _helper = any(f in sys.argv for f in ("--settings", "--train", "--tune", "--fix", "--create-shortcut"))
        _log = open(os.devnull if _helper else APP_DIR / "dictate.log", "w", encoding="utf-8", buffering=1)  # fresh each launch
        sys.stdout = sys.stderr = _log
    except Exception:
        pass

_GPU_DIR = APP_DIR / "gpu"
if _GPU_DIR.exists():  # optional NVIDIA runtime (scripts/get_gpu.ps1): cuBLAS + cuDNN DLLs
    try:
        os.add_dll_directory(str(_GPU_DIR))
    except Exception:
        pass
    os.environ["PATH"] = str(_GPU_DIR) + os.pathsep + os.environ.get("PATH", "")

import keys  # noqa: E402
import llm  # noqa: E402
import micstate  # noqa: E402
import icons  # noqa: E402
import widget  # noqa: E402
from appconfig import (LEARNED_HEADER, REPL_HEADER, VOCAB_HEADER, append_lines,  # noqa: E402
                       load_config, read_lines, read_pack, save_config)
import textproc  # noqa: E402

try:  # crisp UI and correct positions on scaled / multi-monitor displays
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

SAMPLE_RATE = 16000

def llm_words(s):
    return re.findall(r"[a-z0-9]+", s.lower().replace("'", ""))


# ---------- clipboard + paste (ctypes, no extra dependency) ----------
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
CF_UNICODETEXT = 13


def _open_clipboard():
    for _ in range(75):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def get_clipboard_text():
    if not _open_clipboard():
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]


def _clip_put(fmt, data):
    h = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    user32.SetClipboardData(fmt, h)


def set_clipboard_text(text, private=False):
    """private=True: Windows clipboard history (Win+V), cloud clipboard sync and clipboard-monitoring
    apps are told to ignore this text."""
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        if text:
            _clip_put(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"))
            if private:
                zero = (0).to_bytes(4, "little")
                for name in ("ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory",
                             "CanUploadToCloudClipboard"):
                    _clip_put(user32.RegisterClipboardFormatW(name), zero)
        return True
    finally:
        user32.CloseClipboard()


def beep(freq, ms, enabled=True):
    if enabled:
        try:
            import winsound
            threading.Thread(target=winsound.Beep, args=(freq, ms), daemon=True).start()
        except Exception:
            pass


def foreground_context():
    """(kind, hint) for the app you're dictating into: email, chat, code, ai, document or other. Never stored."""
    try:
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = u.GetForegroundWindow()
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
        k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        k.CloseHandle(h)
        exe = os.path.basename(buf.value).lower()
        tbuf = ctypes.create_unicode_buffer(300)
        u.GetWindowTextW(hwnd, tbuf, 300)
        title = tbuf.value.lower()
    except Exception:
        return "other", None
    if exe in ("outlook.exe", "olk.exe", "thunderbird.exe") or any(t in title for t in ("gmail", "outlook", "inbox", "mail")):
        kind = "email"
    elif exe in ("slack.exe", "teams.exe", "ms-teams.exe", "discord.exe", "whatsapp.exe", "telegram.exe", "signal.exe") \
            or any(t in title for t in ("slack", "microsoft teams", "discord", "whatsapp", "messages")):
        kind = "chat"
    elif any(t in title for t in ("chatgpt", "claude", "gemini", "copilot", "perplexity", "grok")):
        kind = "ai"
    elif exe in ("code.exe", "cursor.exe", "pycharm64.exe", "idea64.exe", "windowsterminal.exe", "powershell.exe",
                 "cmd.exe", "devenv.exe", "windsurf.exe", "zed.exe", "sublime_text.exe", "notepad++.exe"):
        kind = "code"
    elif exe in ("winword.exe", "notion.exe", "obsidian.exe", "onenote.exe", "wordpad.exe") or "google docs" in title:
        kind = "document"
    else:
        kind = "other"
    hint = {
        "email": "The text is going into an email: use complete sentences and normal punctuation.",
        "chat": "The text is going into a chat message: keep it casual; short sentences are fine.",
        "ai": "The text is a prompt for an AI assistant: keep every detail and instruction exactly.",
        "code": "The text is going into a code editor or terminal (a comment, commit message or a prompt for an AI "
                "coding tool): keep code names, file names and technical terms exactly as spoken.",
        "document": "The text is going into a document: use complete sentences and normal punctuation.",
    }.get(kind)
    return kind, hint


def single_instance():
    handle = kernel32.CreateMutexW(None, False, "VoiceTextInterpreter_single_instance")
    return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


SETTINGS_EVENT = "VoiceTextInterpreter_open_settings"
kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]


def ask_running_instance_for_settings():
    """Launching Specialized Voice-Text Interpreter again while it runs opens its Settings window instead."""
    h = kernel32.OpenEventW(0x0002, False, SETTINGS_EVENT)  # EVENT_MODIFY_STATE
    if h:
        kernel32.SetEvent(h)
        kernel32.CloseHandle(h)


def watch_settings_requests(callback):
    h = kernel32.CreateEventW(None, False, False, SETTINGS_EVENT)

    def loop():
        while True:
            if kernel32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
                callback()

    threading.Thread(target=loop, daemon=True).start()


# ---------- audio helpers ----------
def prepare_audio(audio, normalize):
    audio = audio.astype("float32")
    if len(audio) == 0:
        return audio
    audio = audio - float(np.mean(audio))  # remove DC offset
    if normalize:
        peak = float(np.max(np.abs(audio)))
        rms = float(np.sqrt(np.mean(audio ** 2)))
        if rms > 1e-5:
            gain = min(0.08 / rms, 0.95 / max(peak, 1e-6), 30.0)  # aim for a healthy level, never clip
            if gain > 1.0:
                audio = audio * gain
    pad = np.zeros(int(0.25 * SAMPLE_RATE), dtype="float32")  # a little silence helps the first/last word
    return np.concatenate([pad, audio, pad])


def boost_gain(audio):
    """Level-boost quiet audio so the voice detector hears soft speech (does not change the recording)."""
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    if rms > 1e-5:
        peak = float(np.max(np.abs(audio)))
        gain = min(0.08 / rms, 0.95 / max(peak, 1e-6), 30.0)
        if gain > 1.0:
            return audio * gain
    return audio


class Rec:
    """State of one dictation while it is being recorded and decoded."""

    def __init__(self, max_seconds):
        self.buf = np.zeros(int(max_seconds * SAMPLE_RATE) + SAMPLE_RATE, dtype="float32")
        self.n = 0                 # samples recorded so far
        self.active = True
        self.cancelled = False
        self.started_at = time.time()
        self.cut = 0               # start of the still-open stretch of speech
        self.committed = []        # texts of stretches that ended in a real pause
        self.live_text = ""        # latest decode of the open stretch
        self.snap_len = 0          # audio length that decode covered
        self.snap_speech_end = 0
        self.speech_end = 0        # last sample where speech was heard
        self.spec = None           # (raw, final, rules_text, llm_used) prepared before the user pressed stop
        self.live_words = []       # [(word, start_s, end_s)] of the open stretch, in recording time
        self.committed_words = []  # same, for finished stretches
        self.kind, self.hint = "other", None   # which app you're dictating into (memory only)
        self.thread = None


class Dictation:
    def __init__(self):
        self.reload()
        self.recording = False
        self.enabled = bool(self.cfg.get("start_active", True))
        self.suspended = False            # True while the Settings window is open
        self.settings_proc = None
        self.hooks_installed = False
        self.on_settings_closed = lambda saved: None
        self.mic_muted = False
        self._clip_token = self._mem_token = None
        self.on_mic_change = lambda muted: None
        self.rec = None
        self.pending = 0                  # dictations finished recording but not yet pasted
        self.level = 0.0                  # live mic level 0..1 for the overlay
        self.stream = None
        self.model = None
        self.state_cb = lambda state: None
        self.notify = lambda color, text: None
        self.lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.fin_q = queue.Queue()
        self.llm_cache = {}               # sentence -> cleaned sentence (finished sentences are never cleaned twice)
        threading.Thread(target=self._finalizer_loop, daemon=True).start()
        self.last_final = ""
        self.last_raw = ""
        self.last_stage1, self.last_llm_used = "", False
        self.started_by = None
        self.llm = llm.LocalLLM(APP_DIR, self.cfg)

    # ----- settings -----
    def reload(self):
        self.cfg = load_config()
        vocab_lines = read_lines("vocab.txt", VOCAB_HEADER)
        self.terms, alias_rules = textproc.parse_vocab(vocab_lines)
        manual = textproc.parse_rules(read_lines("replacements.txt", REPL_HEADER))
        learned = textproc.parse_rules(read_lines("learned.txt", LEARNED_HEADER))
        # built-in word packs: used for spelling fixes and the AI, not the speech prompt
        self.personal_terms = list(self.terms)
        pack_terms, pack_alias, pack_repl = [], [], []
        for pack in self.cfg.get("word_packs") or []:
            lines = read_pack(pack)
            t, a = textproc.parse_vocab([l for l in lines if "=>" not in l])
            pack_terms += t
            pack_alias += a
            pack_repl += textproc.parse_rules([l for l in lines if "=>" in l])
        self.pack_terms = [t for t in pack_terms if t not in self.personal_terms]
        self.terms = self.personal_terms + self.pack_terms
        self.alias_pairs = alias_rules + pack_alias + learned
        self.compiled = textproc.compile_rules(alias_rules + pack_alias + learned + manual + pack_repl)
        if not textproc.DICTIONARY:  # real-word list so learned spellings never hijack everyday words
            textproc.load_dictionary(APP_DIR / "models" / self.cfg.get("model", "small.en") / "tokenizer.json")
        self.triggers = []
        for hk, md in ((self.cfg.get("hotkey"), self.cfg.get("mode")), (self.cfg.get("hotkey2"), self.cfg.get("mode2"))):
            if hk:
                self.triggers.append({"parts": [p.strip() for p in hk.lower().split("+")], "mode": md or "hold", "prev": False})
        self.hotkey_parts = sorted({p for t in self.triggers for p in t["parts"]})  # all keys to wait on before pasting
        self.fix_parts = [p.strip() for p in self.cfg["fix_hotkey"].lower().split("+")]
        self.toggle_parts = [p.strip() for p in (self.cfg.get("toggle_hotkey") or "").lower().split("+") if p.strip()]
        if hasattr(self, "llm"):
            self.llm.cfg = self.cfg
        if getattr(self, "hooks_installed", False):
            self._update_mouse_hook()
        # words the LLM is allowed to introduce: your vocabulary and what your rules write
        self.allowed_words = set()
        for term in self.terms + [d for _, d in self.alias_pairs]:
            self.allowed_words |= set(llm_words(term))
        # your own recent corrections become few-shot examples for the LLM
        self.examples = []
        pairs_path = APP_DIR / "pairs.jsonl"
        if pairs_path.exists():
            try:
                rows = [json.loads(l) for l in pairs_path.read_text(encoding="utf-8").splitlines()[-40:] if l.strip()]
                self.examples = [(r["before"], r["after"]) for r in rows
                                 if r.get("before") and r.get("after") and len(r["before"]) < 240][-4:]
            except Exception:
                pass

    def _engines(self):
        """Speech engines to try, best first: big model on the NVIDIA GPU, then the small one on the CPU."""
        big = APP_DIR / "models" / "large-v3-turbo"
        out = []
        if self.cfg.get("use_gpu", True) and (big / "model.bin").exists():
            out.append((str(big), "cuda", "float16", "large-v3-turbo on GPU"))
        name = self.cfg["model"]
        local = APP_DIR / "models" / name
        out.append((str(local) if local.exists() else name, self.cfg.get("device", "cpu"),
                    self.cfg.get("compute_type", "int8"), f"{name} on CPU"))
        if out[-1][1] != "cpu":  # whatever was configured, always end with a plain CPU fallback
            out.append((out[-1][0], "cpu", "int8", f"{name} on CPU"))
        return out

    def load_model(self):
        from faster_whisper import WhisperModel
        threads = self.cfg.get("whisper_threads") or max(4, min(8, (os.cpu_count() or 8) // 2))
        self.model, self.engine = None, ""
        for source, device, compute, label in self._engines():
            try:
                model = WhisperModel(source, device=device, compute_type=compute, cpu_threads=threads,
                                     local_files_only=True)
                if device == "cuda":  # make sure CUDA really works (the generator is lazy), otherwise fall back
                    list(model.transcribe(np.zeros(SAMPLE_RATE, dtype="float32"), language=self.cfg["language"])[0])
                self.model, self.engine = model, label
                break
            except Exception as e:
                print(f"speech engine '{label}' unavailable ({e}); trying the next one")
        if self.model is None:
            raise RuntimeError("no speech engine could be loaded")
        print(f"speech engine: {self.engine}")
        # warm-up so the first real dictation is fast
        list(self.model.transcribe(np.zeros(SAMPLE_RATE, dtype="float32"), language=self.cfg["language"])[0])

    def start_llm(self):
        if not self.cfg["llm_enabled"]:
            return
        if not self.llm.available():
            print("LLM files not found; running without LLM cleanup")
            return
        t0 = time.time()
        if self.llm.start():
            print(f"LLM ready in {time.time() - t0:.1f}s")
            self.llm.clean("warm up the model please now", self.terms, self.allowed_words)  # fill the prompt cache
        else:
            print(f"LLM unavailable: {self.llm.error}")

    def llm_pass(self, text, hint=None):
        """Run each line through the local LLM. Returns (text, used)."""
        if not (self.cfg["llm_enabled"] and self.llm.ready) or len(text.split()) < self.cfg["llm_min_words"]:
            return text, False
        lines, used = [], False
        for line in text.split("\n"):
            units = []
            for unit in re.split(r"(?<=[.!?])\s+", line):
                if len(unit.split()) < 3:
                    units.append(unit)
                    continue
                key = (unit, tuple(self.terms[:40]), hint)
                cleaned = self.llm_cache.get(key)
                if cleaned is None:
                    cleaned = self.llm.clean(unit, self._glossary_for(unit), self.allowed_words, self.examples,
                                             self._llm_context(hint))
                    if cleaned is not None:
                        if len(self.llm_cache) > 300:
                            self.llm_cache.clear()
                        self.llm_cache[key] = cleaned
                if cleaned is None:
                    units.append(unit)
                else:
                    units.append(cleaned)
                    used = True
            lines.append(" ".join(units))
        return "\n".join(lines), used

    def _clean(self, raw, hint=None):
        """Raw recognizer text -> (final, rules_only_text, llm_used): rules, then the local LLM, then your spellings win."""
        stage1_cfg = dict(self.cfg, trailing_space=False)
        stage1 = textproc.process(raw, stage1_cfg, self.compiled, self.terms, self.alias_pairs)
        smart, used = self.llm_pass(stage1, hint)
        final = textproc.process(smart if used else stage1, self.cfg, self.compiled, self.terms, self.alias_pairs)
        return final, stage1, used

    def _llm_context(self, hint):
        about = (self.cfg.get("about_me") or "").strip()
        parts = ([f"About the speaker: {about[:300]}"] if about else []) + ([hint] if hint else [])
        return "\n".join(parts) or None

    def _glossary_for(self, text):
        """Your own words always, plus the word-pack terms that plausibly appear in this sentence."""
        return self.personal_terms[:40] + textproc.relevant_terms(text, self.pack_terms, limit=20)

    def clean_text(self, raw):
        final, self.last_stage1, self.last_llm_used = self._clean(raw)
        return final

    def initial_prompt(self, prev_text=""):
        parts = []
        about = (self.cfg.get("about_me") or "").strip()
        if about:
            parts.append(about[:200])
        if self.cfg.get("style_prompt"):
            parts.append(self.cfg["style_prompt"].strip())
        if self.personal_terms:  # your own words only: the speech model's prompt is short
            parts.append("Glossary: " + ", ".join(self.personal_terms[:60]) + ".")
        if prev_text:
            parts.append(prev_text[-160:])
        return " ".join(parts) or None

    # ----- recording -----
    def _audio_cb(self, indata, frames, t, status):
        rec = self.rec
        if rec is None or not rec.active:
            return
        x = indata[:, 0]
        m = len(x)
        if rec.n + m <= len(rec.buf):
            rec.buf[rec.n:rec.n + m] = x
            rec.n += m
        rms = float(np.sqrt(np.mean(x * x))) if m else 0.0
        self.level = max(0.0, min(1.0, (20.0 * math.log10(rms + 1e-6) + 55.0) / 40.0))

    def _pick_device(self):
        dev = self.cfg.get("mic_device")
        if dev is None:
            return None
        if isinstance(dev, int):
            return dev
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and str(dev).lower() in d["name"].lower():
                return i
        print(f"Mic '{dev}' not found; using default")
        return None

    def _refresh_state(self):
        if not self.enabled:
            state = "paused"
        elif self.recording:
            state = "recording"
        elif self.pending > 0:
            state = "working"
        else:
            state = "idle"
        self.state_cb(state)

    def set_enabled(self, on):
        on = bool(on)
        if on == self.enabled:
            return
        self.enabled = on
        if not on and self.recording:
            self.cancel()
        keys.set_mouse_swallow(on)  # while off, Mouse 5 works normally again in every app
        print("Voice typing is now " + ("ON" if on else "OFF"))
        self._refresh_state()
        self.notify("green" if on else "grey", "Voice typing on" if on else "Voice typing off")

    def start(self):
        with self.lock:
            if not self.enabled or self.recording or self.model is None:
                return
            rec = Rec(self.cfg["max_seconds"])
            if self.cfg.get("use_app_context", True):
                rec.kind, rec.hint = foreground_context()
            self.rec = rec
            try:
                self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", latency="low",
                                             device=self._pick_device(), callback=self._audio_cb)
                self.stream.start()
            except Exception as e:
                rec.active = False
                print(f"Microphone error: {e}")
                beep(300, 300, self.cfg["sounds"])
                self.notify("grey", "Can't open the microphone")
                return
            self.recording = True
        print("recording started")
        beep(880, 60, self.cfg["sounds"])
        rec.thread = threading.Thread(target=self._stream_loop, args=(rec,), daemon=True)
        rec.thread.start()
        threading.Thread(target=self._max_guard, args=(rec,), daemon=True).start()
        self._refresh_state()

    def _max_guard(self, rec):
        while rec.active:
            if time.time() - rec.started_at > self.cfg["max_seconds"]:
                self.stop()
                return
            time.sleep(0.5)

    def _close_stream(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass

    def cancel(self):
        with self.lock:
            if not self.recording:
                return
            self.recording = False
            self.rec.active = False
            self.rec.cancelled = True
            self._close_stream()
        beep(300, 120, self.cfg["sounds"])
        self._refresh_state()

    def stop(self):
        with self.lock:
            if not self.recording:
                return
            self.recording = False
            rec = self.rec
            rec.active = False
            self._close_stream()
            self.pending += 1
        print(f"recording stopped ({rec.n / SAMPLE_RATE:.1f}s of audio)")
        beep(660, 60, self.cfg["sounds"])
        self.fin_q.put(rec)
        self._refresh_state()

    # ----- streaming recognition: decode while the user is still talking -----
    def _vad(self, audio):
        """[(start, end)] sample offsets of speech inside audio (silero VAD that ships with faster-whisper)."""
        if len(audio) < int(0.2 * SAMPLE_RATE):
            return []
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(threshold=self.cfg["vad_threshold"], min_speech_duration_ms=150,
                          min_silence_duration_ms=200, speech_pad_ms=0)
        return [(t["start"], t["end"]) for t in get_speech_timestamps(boost_gain(audio), opts)]

    def _prev_text(self, rec):
        if rec.committed:
            return " ".join(rec.committed)
        # continuing a thought in the same app within 2 minutes: give the recognizer your previous sentence
        if self.last_final and time.time() - getattr(self, "last_final_at", 0) < 120 \
                and getattr(self, "last_kind", None) == rec.kind:
            return self.last_final
        return ""

    def _compose(self, rec):
        """Raw text for the whole recording, with punctuation fixed from where you actually paused."""
        words = rec.committed_words + rec.live_words
        if self.cfg.get("punctuate_pauses", True) and words:
            return textproc.punctuate_words(words, self.cfg.get("pause_profile"))
        return " ".join(t for t in rec.committed + [rec.live_text] if t).strip()

    def _stream_loop(self, rec):
        sr = SAMPLE_RATE
        try:
            while rec.active:
                time.sleep(0.12)
                n = rec.n
                if n - rec.cut < int(0.5 * sr):
                    continue
                lo = max(rec.cut, n - int(8 * sr))
                for _, e in self._vad(rec.buf[lo:n]):
                    rec.speech_end = max(rec.speech_end, lo + e)
                if rec.speech_end <= rec.cut:
                    if n - rec.cut > 3 * sr:  # only silence so far: keep the open segment from growing
                        rec.cut = rec.snap_len = rec.snap_speech_end = n - int(0.5 * sr)
                    continue
                trailing = (n - rec.speech_end) / sr
                undecoded = rec.speech_end > rec.snap_speech_end + int(0.2 * sr)
                since = (n - rec.snap_len) / sr
                if undecoded and (trailing >= self.cfg.get("stream_pause_s", 0.2) or since >= 5.0):
                    self._live_decode(rec, n)
                elif (not undecoded) and rec.live_text and trailing >= 0.6 and n - rec.cut > 25 * sr:
                    # only very long stretches are split (at a pause); otherwise the recognizer always sees the
                    # whole thought, so a pause to think doesn't become a sentence end
                    rec.committed.append(rec.live_text)
                    rec.committed_words += rec.live_words
                    rec.cut = min(n, rec.speech_end + int(0.4 * sr))
                    rec.live_text, rec.live_words, rec.snap_len, rec.snap_speech_end = "", [], rec.cut, rec.cut
        except Exception as e:
            print(f"stream loop error: {e}")

    def _live_decode(self, rec, n):
        se, cut = rec.speech_end, rec.cut
        text, words = self._whisper_words(rec.buf[cut:n].copy(), self._prev_text(rec))
        off = cut / SAMPLE_RATE
        rec.live_text, rec.live_words = text, [(w, s + off, e + off) for w, s, e in words]
        rec.snap_len, rec.snap_speech_end = n, se
        raw = self._compose(rec)
        if raw and rec.active:  # get the cleanup done now, while the user is still pausing
            final, stage1, used = self._clean(raw, rec.hint)
            rec.spec = (raw, final, stage1, used)

    def _whisper(self, audio, prev_text=""):
        """float32 mono 16 kHz -> raw recognized text ('' if nothing real was said)."""
        return self._whisper_words(audio, prev_text)[0]

    def _whisper_words(self, audio, prev_text=""):
        """-> (text, [(word, start_s, end_s)]) with times relative to the start of `audio`."""
        seconds = len(audio) / SAMPLE_RATE
        if seconds < 0.25:
            return "", []
        audio = prepare_audio(audio, self.cfg["normalize_audio"])
        timed = bool(self.cfg.get("punctuate_pauses", True))
        with self.model_lock:
            segments, _ = self.model.transcribe(
                audio,
                language=self.cfg["language"],
                beam_size=self.cfg["beam_size"],
                initial_prompt=self.initial_prompt(prev_text),
                vad_filter=True,
                vad_parameters=dict(threshold=self.cfg["vad_threshold"], min_silence_duration_ms=600, speech_pad_ms=300),
                condition_on_previous_text=False,
                without_timestamps=not timed,
                word_timestamps=timed,
                temperature=[0.0, 0.2, 0.4],
                no_speech_threshold=0.5,
                log_prob_threshold=-1.2,
                compression_ratio_threshold=2.4,
            )
            segments = list(segments)
        raw = " ".join(sg.text.strip() for sg in segments).strip()
        if not raw or textproc.is_hallucination(raw, seconds):
            return "", []
        sp = (self.cfg.get("style_prompt") or "").strip().lower()
        if sp and raw.lower().strip(" .") == sp.strip(" ."):  # model echoed the style prompt on faint audio
            return "", []
        pad = 0.25  # prepare_audio adds this much silence in front
        words = [(w.word, w.start - pad, w.end - pad) for sg in segments for w in (sg.words or [])] if timed else []
        return raw, words

    def transcribe_audio(self, audio):
        """Whole clip in one go (used by --transcribe). Returns (raw_text, final_text)."""
        raw = self._whisper(audio)
        return raw, (self.clean_text(raw) if raw else "")

    # ----- finishing a dictation -----
    def _finalizer_loop(self):
        while True:
            rec = self.fin_q.get()
            try:
                self._finalize(rec)
            except Exception as e:
                print(f"Transcription error: {e}")
                beep(300, 300, self.cfg["sounds"])
                self.notify("grey", "Something went wrong")
            finally:
                with self.lock:
                    self.pending -= 1
                self._refresh_state()

    def _finalize(self, rec):
        sr = SAMPLE_RATE
        t0 = time.time()
        if rec.thread:
            rec.thread.join(timeout=30)
        n = rec.n
        if n / sr < self.cfg["min_seconds"]:
            return
        lo = max(rec.cut, n - int(8 * sr))
        for _, e in self._vad(rec.buf[lo:n]):
            rec.speech_end = max(rec.speech_end, lo + e)
        undecoded = rec.speech_end > rec.snap_speech_end + int(0.15 * sr)
        if undecoded or (not rec.committed and not rec.live_text and rec.speech_end > rec.cut):
            text, words = self._whisper_words(rec.buf[rec.cut:n].copy(), self._prev_text(rec))
            off = rec.cut / SAMPLE_RATE
            rec.live_text, rec.live_words = text, [(w, s + off, e + off) for w, s, e in words]
            rec.spec = None
        raw = self._compose(rec)
        if not raw:
            print("nothing recognized")
            self.notify("grey", "No speech heard")
            return
        if rec.spec and rec.spec[0] == raw:
            _, final, stage1, used = rec.spec  # already cleaned while the user was pausing
        else:
            final, stage1, used = self._clean(raw, rec.hint)
        if not final:
            return
        print(f"[{time.time() - t0:.2f}s after stop{' +llm' if used else ''}] {len(final.split())} words")  # never the text
        self.remember(final, raw)
        self.last_final_at, self.last_kind = time.time(), rec.kind
        if self.cfg.get("keep_history"):
            with open(APP_DIR / "history.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "raw": raw, "rules": stage1,
                                    "llm": used, "final": final}) + "\n")
        self.paste_text(final, self.hotkey_parts)

    def _wait_for_release(self, parts):
        deadline = time.time() + 2
        while time.time() < deadline and any(keys.is_down(k) for k in parts):
            time.sleep(0.02)

    def _keep_minutes(self):
        try:
            return max(0.5, float(self.cfg.get("clipboard_keep_minutes", 10)))
        except Exception:
            return 10.0

    def _clear_clipboard_later(self, text):
        token = self._clip_token = object()

        def clear():
            if self._clip_token is token and get_clipboard_text() == text:
                set_clipboard_text("")
                print("cleared the last dictation from the clipboard")

        t = threading.Timer(self._keep_minutes() * 60, clear)
        t.daemon = True
        t.start()

    def remember(self, final, raw):
        """Your last dictation is kept in memory only, and forgotten after a few minutes."""
        self.last_final, self.last_raw = final, raw
        token = self._mem_token = object()

        def forget():
            if self._mem_token is token:
                self.last_final = self.last_raw = self.last_stage1 = ""
                self.llm_cache.clear()

        t = threading.Timer(self._keep_minutes() * 60, forget)
        t.daemon = True
        t.start()

    def copy_last(self):
        if self.last_final:
            set_clipboard_text(self.last_final, private=True)
            self._clear_clipboard_later(self.last_final)
            self.notify("blue", "Copied")
        else:
            self.notify("grey", "Nothing to copy")

    def wipe_on_quit(self):
        if self.last_final and get_clipboard_text() == self.last_final:
            set_clipboard_text("")
        self.last_final = self.last_raw = self.last_stage1 = ""
        self.llm_cache.clear()

    def paste_text(self, text, wait_parts):
        if self.cfg.get("paste_method") == "none":  # test mode: recognize and log, but don't touch any app
            return
        self._wait_for_release(wait_parts)
        if self.cfg.get("paste_method") == "type":
            keys.type_text(text)
            return
        previous = get_clipboard_text()
        if not set_clipboard_text(text, private=True):
            print("Could not access clipboard; typing the text instead")
            keys.type_text(text)
            return
        time.sleep(0.03)
        keys.send_combo("ctrl+v")
        time.sleep(0.3)  # let the target app read the clipboard
        if self.cfg.get("keep_on_clipboard", True):
            # stays on the clipboard (in case you weren't in a text box), then wiped after a few minutes
            self._clear_clipboard_later(text)
        elif previous is not None:
            set_clipboard_text(previous)

    # ----- fix & learn -----
    def fix_selection(self):
        """Grab the selected text (or the last dictation), let the user correct it, learn from the edit."""
        try:
            self._wait_for_release(self.fix_parts)
            original = get_clipboard_text()
            sentinel = f"\x00voice-text-interpreter-{time.time()}"
            set_clipboard_text(sentinel, private=True)
            keys.send_combo("ctrl+c")
            time.sleep(0.25)
            picked = get_clipboard_text()
            has_selection = bool(picked) and picked != sentinel
            old_text = picked if has_selection else self.last_final
            set_clipboard_text(original or "")
            if not old_text:
                beep(300, 200, self.cfg["sounds"])
                return
            in_f = Path(tempfile.gettempdir()) / "voice_text_interpreter_fix_in.txt"
            out_f = Path(tempfile.gettempdir()) / "voice_text_interpreter_fix_out.txt"
            in_f.write_text(old_text, encoding="utf-8")
            out_f.unlink(missing_ok=True)
            cmd = [sys.executable, "--fix", str(in_f), str(out_f)] if getattr(sys, "frozen", False) \
                else [sys.executable, str(Path(__file__).resolve()), "--fix", str(in_f), str(out_f)]
            subprocess.run(cmd, creationflags=0x08000000)  # CREATE_NO_WINDOW
            if not out_f.exists():
                in_f.unlink(missing_ok=True)
                return  # cancelled
            new_text = out_f.read_text(encoding="utf-8")
            in_f.unlink(missing_ok=True)  # these temp files contain your text: gone as soon as we've read them
            out_f.unlink(missing_ok=True)
            if new_text == old_text:
                return
            if self.cfg.get("save_training_pairs"):  # off by default: whole sentences would stay on disk
                with open(APP_DIR / "pairs.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                        "raw": self.last_raw if old_text == self.last_final else "",
                                        "before": old_text, "after": new_text}) + "\n")
            rules, vocab, skipped = textproc.learn_from_edit(old_text, new_text)
            added_rules = append_lines("learned.txt", LEARNED_HEADER, [f"{s} => {d}" for s, d in rules])
            added_vocab = append_lines("vocab.txt", VOCAB_HEADER, vocab)
            print(f"Learned {len(added_rules)} fix(es) and {len(added_vocab)} new word(s)")
            self.reload()
            if has_selection:  # replace the selected text in place
                self.paste_text(new_text, self.fix_parts)
            else:
                set_clipboard_text(new_text)
            beep(1000, 80, self.cfg["sounds"])
        except Exception as e:
            print(f"Fix error: {e}")

    # ----- hotkeys (polled; see keys.py) -----
    def install_hotkeys(self):
        for combo in [t["parts"] for t in self.triggers] + [self.fix_parts, self.toggle_parts, [self.cfg["cancel_key"]]]:
            for name in combo:
                keys.vk_of(name)  # fail early with a clear message on a typo in config.json
        self._update_mouse_hook()
        keys.set_mouse_swallow(self.enabled)
        self.hooks_installed = True
        threading.Thread(target=self._poll_hotkeys, daemon=True).start()

    def _update_mouse_hook(self):
        mouse = []
        if self.cfg.get("suppress_mouse_buttons"):
            mouse = [n for t in self.triggers for n in t["parts"] if n.startswith(("mouse", "xbutton"))]
        if not keys.start_mouse_hook(mouse) and mouse:
            print("Could not hook the mouse button; it will also reach other apps")

    def start_mic_watch(self):
        threading.Thread(target=self._mic_watch, daemon=True).start()

    def _mic_watch(self):
        """Muted = Windows' mute switch is on for the default mic (or there is no mic), or a recording is
        receiving pure digital silence (what most hardware mute buttons send)."""
        last = None
        while True:
            try:
                muted = micstate.is_muted() is True
                rec = self.rec
                if self.recording and rec is not None and rec.n > int(0.8 * SAMPLE_RATE):
                    tail = rec.buf[rec.n - int(0.6 * SAMPLE_RATE):rec.n]
                    if float(np.max(np.abs(tail))) < 1e-6:
                        muted = True
                self.mic_muted = muted
                if muted != last:
                    last = muted
                    print("microphone is " + ("MUTED" if muted else "live"))
                    self.on_mic_change(muted)
            except Exception as e:
                print(f"mic check error: {e}")
            time.sleep(0.4 if self.recording else 1.0)

    def toggle_recording(self):
        if self.recording:
            self.stop()
        elif self.enabled:
            self.start()
        else:
            self.notify("grey", "Voice typing is off")

    def open_settings(self):
        self.open_window("--settings")

    def open_training(self):
        self.open_window("--train")

    def open_tuning(self):
        self.open_window("--tune")

    def open_window(self, flag):
        with self.lock:
            if self.settings_proc and self.settings_proc.poll() is None:
                return  # already open
            if self.recording:
                self.recording = False
                self.rec.active = False
                self.rec.cancelled = True
                self._close_stream()
            cmd = [sys.executable, flag] if getattr(sys, "frozen", False) \
                else [sys.executable, str(APP_DIR / "dictate.py"), flag]
            self.suspended = True
            keys.set_mouse_swallow(False)  # so "Record" in Settings can see your mouse buttons
            try:
                self.settings_proc = subprocess.Popen(cmd, creationflags=0x08000000)
            except Exception as e:
                self.suspended = False
                keys.set_mouse_swallow(self.enabled)
                print(f"Could not open settings: {e}")
                return
        proc = self.settings_proc

        def wait():
            saved = proc.wait() == 0
            if saved:
                was_llm = self.cfg.get("llm_enabled")
                self.reload()
                if self.cfg.get("llm_enabled") and not self.llm.ready:
                    threading.Thread(target=self.start_llm, daemon=True).start()
                elif was_llm and not self.cfg.get("llm_enabled"):
                    self.llm.stop()
            self.suspended = False
            keys.set_mouse_swallow(self.enabled)
            self.on_settings_closed(saved)
            self._refresh_state()

        threading.Thread(target=wait, daemon=True).start()

    def _poll_hotkeys(self):
        was_fix = was_cancel = was_toggle = False
        last_toggle = 0.0
        while True:
            try:
                if self.suspended:  # Settings window is open (it may be recording a new shortcut)
                    for t in self.triggers:
                        t["prev"] = True
                    was_toggle = was_fix = was_cancel = True
                    time.sleep(0.05)
                    continue
                tog_down = bool(self.toggle_parts) and keys.all_down(self.toggle_parts)
                if tog_down and not was_toggle:
                    self.set_enabled(not self.enabled)
                was_toggle = tog_down
                if not self.enabled:
                    for t in self.triggers:  # stay in sync so nothing fires the moment we are switched back on
                        t["prev"] = keys.all_down(t["parts"])
                    time.sleep(0.05)
                    continue
                fix_down = keys.all_down(self.fix_parts)
                cancel_down = keys.is_down(self.cfg["cancel_key"])
                if cancel_down and not was_cancel and self.recording:
                    self.cancel()
                for t in self.triggers:
                    down = keys.all_down(t["parts"])
                    edge = down and not t["prev"]
                    now = time.time()
                    if t["mode"] == "toggle":
                        if edge and now - last_toggle > 0.3 and not cancel_down:
                            last_toggle = now
                            if self.recording:
                                self.stop()
                            else:
                                self.start()
                                if self.recording:
                                    self.started_by = t
                    else:  # hold to talk
                        if edge and not self.recording and not cancel_down:
                            self.start()
                            if self.recording:
                                self.started_by = t
                        elif not down and self.recording and self.started_by is t:
                            self.stop()
                    t["prev"] = down
                if fix_down and not was_fix and not self.recording:
                    threading.Thread(target=self.fix_selection, daemon=True).start()
                was_fix, was_cancel = fix_down, cancel_down
            except Exception as e:
                print(f"Hotkey poll error: {e}")
            time.sleep(0.012)


# ---------- the little correction window (runs as a separate process: dictate.py --fix in out) ----------
def run_fix_dialog(in_path, out_path):
    import tkinter as tk
    from tkinter import ttk

    old = Path(in_path).read_text(encoding="utf-8")
    root = tk.Tk()
    root.title("Specialized Voice-Text Interpreter: fix text")
    if (APP_DIR / "app.ico").exists():
        try:
            root.iconbitmap(str(APP_DIR / "app.ico"))
        except Exception:
            pass
    root.attributes("-topmost", True)
    root.geometry("640x300")
    ttk.Label(root, text="Correct the text. The app learns from what you change (Ctrl+Enter to save, Esc to cancel).",
              wraplength=610).pack(padx=12, pady=(12, 6), anchor="w")
    row = ttk.Frame(root)  # packed before the text box so a small window can never push the buttons out of view
    row.pack(side="bottom", fill="x", padx=12, pady=10)
    box = tk.Text(root, wrap="word", font=("Segoe UI", 11), undo=True, height=6)
    box.pack(fill="both", expand=True, padx=12)
    box.insert("1.0", old)
    box.focus_set()

    def save(_=None):
        Path(out_path).write_text(box.get("1.0", "end-1c"), encoding="utf-8")
        root.destroy()

    def cancel(_=None):
        root.destroy()

    ttk.Button(row, text="Save & learn", command=save).pack(side="right")
    ttk.Button(row, text="Cancel", command=cancel).pack(side="right", padx=8)
    root.bind("<Control-Return>", save)
    root.bind("<Escape>", cancel)
    root.lift()
    root.focus_force()
    root.mainloop()


def speech_model_missing():
    """Fresh download without setup: explain what to do instead of sitting in the tray with no model."""
    cfg = load_config()
    models = APP_DIR / "models"
    if any((models / n / "model.bin").exists() for n in (cfg.get("model", "small.en"), "large-v3-turbo")):
        return False
    msg = ("The speech model isn't downloaded yet.\n\nRun setup.ps1 in this folder once, "
           "then start the app again. See README.md.")
    print(msg)
    user32.MessageBoxW(None, msg, "Specialized Voice-Text Interpreter", 0x40)  # MB_ICONINFORMATION
    return True


def run_tray():
    import pystray

    app = Dictation()
    tray_icons = {st: icons.draw_icon(64, st) for st in ("loading", "idle", "recording", "working", "paused")}
    status = {"state": "loading"}
    holder = {}

    def widget_wanted():
        return bool(app.cfg.get("widget", True)) and app.enabled and status["state"] != "loading"

    def quit_app(*_):
        app.wipe_on_quit()
        app.llm.stop()
        holder["widget"].stop()
        holder["icon"].stop()

    def on_widget_menu(action):
        if action == "toggle_record":
            app.toggle_recording()
        elif action == "copy_last":
            app.copy_last()
        elif action == "settings":
            app.open_settings()
        elif action == "train":
            app.open_training()
        elif action == "tune":
            app.open_tuning()
        elif action == "off":
            app.set_enabled(False)
        elif action == "hide_widget":
            app.cfg["widget"] = False
            save_config({"widget": False})
            holder["widget"].set_visible(False)
            update_menu()
        elif action == "quit":
            quit_app()

    def on_widget_moved(x, y):
        app.cfg["widget_pos"] = [x, y]
        save_config({"widget_pos": [x, y]})

    w = holder["widget"] = widget.FloatingWidget(
        lambda: app.level, app.cfg.get("widget_pos"), on_click=app.toggle_recording, on_menu=on_widget_menu,
        on_moved=on_widget_moved, is_recording=lambda: app.recording)

    def update_menu():
        try:
            holder["icon"].update_menu()
        except Exception:
            pass

    def toggle_active(icon, item):
        app.set_enabled(not app.enabled)

    def toggle_widget(icon, item):
        app.cfg["widget"] = not app.cfg.get("widget", True)
        save_config({"widget": app.cfg["widget"]})
        w.set_visible(widget_wanted())

    def toggle_llm(icon, item):
        app.cfg["llm_enabled"] = not app.cfg["llm_enabled"]
        save_config({"llm_enabled": app.cfg["llm_enabled"]})
        if app.cfg["llm_enabled"] and not app.llm.ready:
            threading.Thread(target=app.start_llm, daemon=True).start()

    def status_text(item):
        st = status["state"]
        if st == "loading":
            return "Loading... (not ready yet)"
        if not app.enabled:
            return "OFF - not listening"
        label = {"idle": "ON - ready", "recording": "ON - recording", "working": "ON - transcribing"}.get(st, "ON")
        engine = "  -  GPU" if "GPU" in getattr(app, "engine", "") else ""
        return f"{label} ({app.cfg['hotkey']}){engine}" + ("  -  MIC MUTED" if app.mic_muted else "")

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem("Settings...", lambda icon, item: app.open_settings(), default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Active (listening for your shortcut)", toggle_active, checked=lambda item: app.enabled),
        pystray.MenuItem("Show floating widget", toggle_widget, checked=lambda item: bool(app.cfg.get("widget", True))),
        pystray.MenuItem("Smart cleanup (local AI)", toggle_llm, checked=lambda item: bool(app.cfg.get("llm_enabled"))),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Tune to my voice (2 min)...", lambda icon, item: app.open_tuning()),
        pystray.MenuItem("Practice single words...", lambda icon, item: app.open_training()),
        pystray.MenuItem("Copy last dictation", lambda icon, item: app.copy_last()),
        pystray.MenuItem("Open app folder", lambda icon, item: os.startfile(APP_DIR)),
        pystray.MenuItem("Quit", quit_app),
    )
    icon = holder["icon"] = pystray.Icon("Specialized Voice-Text Interpreter", tray_icons["loading"], "Specialized Voice-Text Interpreter (loading...)", menu)

    def set_state(state):
        status["state"] = state
        icon.icon = tray_icons[state]
        icon.title = {"loading": "Specialized Voice-Text Interpreter: loading...", "idle": "Specialized Voice-Text Interpreter: ON (ready)",
                      "recording": "Specialized Voice-Text Interpreter: recording", "working": "Specialized Voice-Text Interpreter: transcribing",
                      "paused": "Specialized Voice-Text Interpreter: OFF"}[state]
        update_menu()
        if state in ("idle", "recording", "working"):
            w.post(state)
        w.set_visible(widget_wanted())

    app.state_cb = set_state
    app.notify = lambda color, text: w.post("toast:" + color, text) if app.cfg.get("widget", True) else None

    def settings_closed(saved):
        w.set_visible(widget_wanted())
        if saved:
            app.notify("green", "Settings saved")
        update_menu()

    app.on_settings_closed = settings_closed

    def mic_changed(muted):
        update_menu()

    app.on_mic_change = mic_changed
    watch_settings_requests(app.open_settings)

    def boot(icon):
        icon.visible = True
        if app.cfg.get("llm_enabled"):
            threading.Thread(target=app.start_llm, daemon=True).start()  # loads in parallel with Whisper
        try:
            app.load_model()
        except Exception as e:
            print(f"Failed to load model: {e}")
            icon.title = "Specialized Voice-Text Interpreter: model failed to load (see dictate.log)"
            return
        app.install_hotkeys()
        app.start_mic_watch()
        app._refresh_state()
        beep(1000, 80, app.cfg["sounds"])
        app.notify("green" if app.enabled else "grey", "Voice typing ready" if app.enabled else "Voice typing is off")
        print(f"Ready. Press {app.cfg['hotkey']} to dictate." if app.enabled else "Ready (OFF).")

    icon.run(setup=lambda i: threading.Thread(target=boot, args=(i,), daemon=True).start())


def cli_transcribe(paths):
    """python dictate.py --transcribe a.wav b.wav  -> prints raw and final text (no hotkeys, no paste)."""
    import wave
    app = Dictation()
    if "--no-llm" in paths:
        paths = [p for p in paths if p != "--no-llm"]
        app.cfg["llm_enabled"] = False
    app.load_model()
    app.start_llm()
    for p in paths:
        with wave.open(p, "rb") as w:
            frames = w.readframes(w.getnframes())
            ch, sw, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        data = np.frombuffer(frames, dtype={1: np.uint8, 2: np.int16, 4: np.int32}[sw]).astype("float32")
        data /= {1: 128.0, 2: 32768.0, 4: 2147483648.0}[sw]
        if sw == 1:
            data -= 1.0
        if ch > 1:
            data = data.reshape(-1, ch).mean(axis=1)
        if rate != SAMPLE_RATE:
            data = np.interp(np.linspace(0, len(data), int(len(data) * SAMPLE_RATE / rate), endpoint=False),
                             np.arange(len(data)), data).astype("float32")
        t0 = time.time()
        raw, final = app.transcribe_audio(data)
        print(f"{p}\n  raw  : {raw}\n  rules: {app.last_stage1}\n  final: {final}   {'[LLM used]' if app.last_llm_used else '[rules only]'}\n"
              f"  ({time.time() - t0:.2f}s for {len(data) / SAMPLE_RATE:.1f}s of audio)")
    app.llm.stop()


def cli_clean(texts):
    """python dictate.py --clean "raw text"  -> runs text (no audio) through rules + LLM."""
    app = Dictation()
    app.start_llm()
    for t in texts:
        t0 = time.time()
        final = app.clean_text(t)
        print(f"in   : {t}\nrules: {app.last_stage1}\nfinal: {final}   {'[LLM used]' if app.last_llm_used else '[rules only]'}  ({time.time() - t0:.2f}s)\n")
    app.llm.stop()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--fix"]:
        run_fix_dialog(args[1], args[2])
        sys.exit(0)
    if args[:1] == ["--settings"]:
        import settings_ui
        sys.exit(settings_ui.run())
    if args[:1] == ["--train"]:
        import train_ui
        sys.exit(train_ui.run())
    if args[:1] == ["--tune"]:
        import tune_ui
        sys.exit(tune_ui.run())
    if args[:1] == ["--create-shortcut"]:
        import appconfig
        print("created", appconfig.create_desktop_shortcut())
        sys.exit(0)

    import numpy as np  # noqa: E402  (heavy imports after the cheap --fix path)
    import sounddevice as sd  # noqa: E402

    if args[:1] == ["--list-mics"]:
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                print(i, d["name"])
        sys.exit(0)
    if args[:1] == ["--transcribe"]:
        cli_transcribe(args[1:])
        sys.exit(0)
    if args[:1] == ["--clean"]:
        cli_clean(args[1:])
        sys.exit(0)

    if not single_instance():
        print("Specialized Voice-Text Interpreter is already running: opening its Settings.")
        ask_running_instance_for_settings()
        sys.exit(0)
    if speech_model_missing():
        sys.exit(1)
    run_tray()
