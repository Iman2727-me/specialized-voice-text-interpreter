# Specialized Voice-Text Interpreter

Voice typing for Windows that never sends your voice anywhere. Press a hotkey, talk, press it again, and your words are
typed wherever your cursor is: an email, a chat, a code editor.

Cloud dictation tools send your audio to someone else's server and tend to mangle technical words. This one runs
speech recognition and text cleanup on your own PC, and learns how *you* say your jargon ("cube control" becomes `kubectl`).

No account, no API key, no subscription.

![The floating pill in its four states: ready, hearing you, thinking, and showing a message](docs/images/pill-states.png)

## Try it

### 1. In ten seconds: the text engine, no setup

Any operating system, Python 3.12 or newer, nothing to install or download:

```
git clone https://github.com/Iman2727-me/specialized-voice-text-interpreter.git
cd specialized-voice-text-interpreter
python demo.py
```

```
heard : can you check the fast api logs and the post gress backup
typed : Can you check the FastAPI logs and the Postgres backup?
```

Pass your own text too: `python demo.py "um i pushed it to git hub"`.

### 2. The full app (Windows 10/11, 64-bit)

You need 64-bit [Python 3.12+](https://www.python.org/downloads/) and about 2 GB of free disk space. In the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```

This creates a private `.venv` in the folder and downloads the models once (about 1.3 GB, checksummed). Nothing is
installed system-wide. Add `-SpeechOnly` to skip the cleanup model and download about 0.5 GB instead.

**No microphone?** Let Windows' built-in voice speak for you and watch the whole pipeline run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\try_without_mic.ps1 "Can you check the fast A P I logs before Friday"
```

**Start the app:**

```powershell
.\run.bat
```

A small dark pill appears at the top of the screen once the models are loaded. Click into any text box, then hold
**Ctrl+Shift+Space**, talk, and let go.

To remove it, quit from the tray icon and delete the folder. If you used "Start when I sign in" or "Create desktop
shortcut" in Settings, turn off the first and delete the second.

## Shortcuts

All of these can be changed in Settings.

| Action | Default |
|---|---|
| Dictate while holding | **Ctrl+Shift+Space** |
| Start / stop dictating | **Mouse 5** (the forward side button), or click the pill |
| Turn listening on / off | **Ctrl+Alt+D** |
| Fix a mistake and teach the app | Select the wrong text, **Ctrl+Alt+F**, correct it, **Ctrl+Enter** |
| Cancel a recording | **Esc** |

While the app is on, Mouse 5 is reserved for dictation and does not reach your browser. Right-click the pill or the tray
icon for Settings, "Copy last dictation" and Quit.

## What it does

- **Keeps your exact words.** By default it only changes punctuation, capitals and misheard terms, and removes "um"
  and stutters. If the language model changes a word, its answer is thrown away.
- **Uses your pauses.** A thinking pause does not become a full stop; a real pause before "and" earns a comma.
- **Learns your vocabulary.** Add words yourself, correct them as you go, or read a few paragraphs aloud and let it work
  out how you say them. Real English words are never turned into your terms by a sound-alike guess.
- **Knows some jargon already.** A word list for software and AI terms is included.
- **Understands a few commands:** "new line", "new paragraph", "scratch that".
- **Optional NVIDIA upgrade.** A larger, more accurate speech model on the graphics card.

| Teach it your words | Tune it to your voice |
|---|---|
| ![Settings window, vocabulary tab](docs/images/settings-vocabulary.png) | ![Voice tuning window with a paragraph to read](docs/images/tune-to-my-voice.png) |

## How it works

```mermaid
flowchart LR
    K[Hotkey] --> R[Record<br/>in memory]
    R --> V[Voice detection<br/>Silero]
    V --> W[Speech to text<br/>Whisper]
    W --> P[Pause-based<br/>punctuation]
    P --> T[Rules and<br/>vocabulary]
    T --> L[Local LLM<br/>Llama 3.2 1B]
    L --> G{Same words?}
    G -- yes --> C[Paste at cursor]
    G -- no: keep the<br/>rules' text --> C
```

Decoding starts while you are still talking, so part of the work is done before you stop. The language model is optional
at every step: if it is missing, slow or wrong, the rule-based text is used.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) covers the design decisions, the module map and the trade-offs.

**Built with:** Python, [faster-whisper](https://github.com/SYSTRAN/faster-whisper),
[llama.cpp](https://github.com/ggml-org/llama.cpp), Tkinter, Pillow, and the Windows API through `ctypes`.

## Measured results

One PC (Ryzen 7 5700X, RTX 3060, Windows 11), one 9.4-second synthetic-voice recording fed in at real speed, with other
programs running. Treat these as a rough guide.

| Speech model | Text ready after you stop talking |
|---|---|
| `small.en` on the CPU (default) | 4.8 to 7.7 s (4 runs) |
| `large-v3-turbo` on the GPU (optional) | 1.2 to 1.4 s (2 runs) |

Text cleanup on the 14 cases in `eval_cases.jsonl`, scored against hand-written answers by `eval_llm.py`:

| Mode | Exact match | Mean word error |
|---|---|---|
| Smoothing on, rules + LLM | 9 / 14 | 0.031 |
| Smoothing on, rules only | 6 / 14 | 0.116 |
| Default (exact words), rules + LLM | 7 / 14 | 0.200 |
| Default (exact words), rules only | 5 / 14 | 0.200 |

The answers are written for smoothing mode, where "send it to Sam, no wait, send it to Dave" becomes "Send it to Dave."
The default mode keeps all of those words on purpose, so it scores lower here. The set is small, and there is no
measurement of recognition accuracy on real voices.

## Privacy and security

- **Network:** only the setup scripts download anything. The app blocks model downloads at runtime and makes no
  requests except to its own language model on `127.0.0.1`.
- **Audio** stays in memory and is never saved.
- **Text:** no history is kept unless you turn it on. Logs hold timings and word counts, not your words. The "fix"
  window passes the selected text through a temporary file that is deleted when the window closes.
- **Clipboard:** text is inserted by pasting. Your last dictation stays on the clipboard for 10 minutes, marked so
  Windows clipboard history and cloud sync skip it, and is then wiped.
- **Local model server:** listens on `127.0.0.1` only, with a random key created at each launch, and closes with the app.
- **On disk:** your settings (`config.json`), your words (`vocab.txt`, `replacements.txt`) and learned fixes
  (`learned.txt`). If you fork this repo, check `vocab.txt` before committing: it is tracked, and the app adds to it.

## Limitations

- Windows only, English only.
- On a CPU, expect to wait a few seconds after you stop.
- Pasting replaces whatever was on your clipboard.
- Windows does not let it type into programs running as administrator, unless it also runs as administrator.
- It is unsigned, records the microphone and watches for hotkeys, so security software on a managed PC may flag it.
- A 1B language model fixes punctuation well but often misses things such as "lets" → "let's".

## Development

```powershell
python -m unittest discover -s tests -t .                    # 25 tests; no packages, models or microphone needed
.venv\Scripts\python dictate.py --clean "raw text"           # rules + LLM on typed text
.venv\Scripts\python dictate.py --transcribe recording.wav   # the full pipeline on a file
.venv\Scripts\python eval_llm.py --smooth                    # the scores above
.\run_console.bat                                            # the app with a visible console
```

| Script | What it does |
|---|---|
| `scripts\get_gpu.ps1` | Optional NVIDIA upgrade, about 2.7 GB to download |
| `scripts\build_exe.ps1` | Standalone app that needs no Python (about 1.4 GB zipped). Use a short folder path |

The unit tests cover the text rules, the guard around the language model and the voice-tuning maths.

## Troubleshooting

- **Mouse 5 does nothing:** use Ctrl+Shift+Space, or go to Settings → Shortcuts → Record and press the button you want.
- **An app ignores the paste:** Settings → Advanced → "Type it out".
- **It hears nothing:** Settings → Microphone shows a live level meter.
- **It does not start:** run `run_console.bat` to see why, or read `dictate.log`.

## License

[MIT](LICENSE). Third-party components and models keep their own licences, listed in [NOTICE.txt](NOTICE.txt).
Built with Llama.
