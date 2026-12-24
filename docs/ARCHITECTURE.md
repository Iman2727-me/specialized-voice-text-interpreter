# Architecture

## Goals, in order

1. Never send audio or text off the machine.
2. Never change what the speaker said without being asked to.
3. Feel quick enough to use for short messages.

Most decisions below follow from the second goal. A dictation tool that is wrong in obvious ways is annoying; one that
quietly swaps a word is worse, because you stop trusting it.

## Life of a dictation

1. `keys.py` polls the hotkey state. `dictate.py` opens the microphone and copies samples into a preallocated buffer.
2. A streaming thread runs voice detection on the latest audio about eight times a second. When you pause, or after
   five seconds of undecoded speech, it decodes the open stretch and prepares a cleaned version.
3. When you stop, a single worker thread finishes the job. If nothing new was said since the last decode, the prepared
   text is used as it is. Otherwise the open stretch is decoded again. One worker means dictations are typed in the
   order they were spoken.
4. `textproc.punctuate_words` corrects punctuation using the gaps between word timestamps.
5. `textproc.process` applies the rules: fillers, stutters, voice commands, vocabulary.
6. `llm.py` offers each sentence to the local language model and checks the answer (below).
7. The rules run once more, so your spellings win over the model's, and the text is pasted.

Stretches are split only after 25 seconds, and only at a pause, because Whisper punctuates better when it sees the whole
thought.

## The language model is not trusted

The cleanup model is Llama 3.2 1B, small enough for a laptop CPU. Models this size sometimes answer the text, drop the
end of a sentence, or swap in a synonym. So its output is only a suggestion:

- In the default mode `same_words` compares input and output word by word. Punctuation, capitals and spacing may differ,
  and a misheard phrase may become one of your vocabulary terms. Any other difference discards the answer.
- `is_trustworthy` applies in both modes. It rejects invented words, large changes in length, a missing ending, and any
  "not" or "never" that was not spoken.
- A timeout, a crash or a missing model has the same result as a rejected answer: the rule-based text is used.

This gives up some improvements. A better sentence is thrown away if it changed one word.

## Correcting terms without breaking ordinary words

`snap_to_vocab` compares one to three neighbouring words with your terms by spelling and by a small phonetic key. The
risk is turning ordinary speech into jargon, so:

- Real English words change only on an exact match. The word list comes from the Whisper tokenizer, which is already on
  disk, so there is no extra dictionary to ship.
- A phrase made of very common words is never touched, and neither is part of a larger token such as `next.js`.
- An automatically learned spelling must sound like its term, and must not sound more like another of your terms.

## Pauses as punctuation

Whisper guesses punctuation from text alone, so it can put a full stop where the speaker was only thinking. Word
timestamps show how long each pause was. A full stop after "the" is removed at any length; a comma before "and" needs
a real pause. The thresholds have defaults, and "Tune to my voice" measures yours while you read aloud. Reading is
smoother than speaking, so measured values are blended half and half with the defaults and kept within limits.

## Windows details

- **Hotkeys are polled**, not hooked. This needs no administrator rights, and Windows cannot silently remove it. The one
  hook is for mouse side buttons, which have to be swallowed so the browser does not navigate.
- **The pill never takes focus** (`WS_EX_NOACTIVATE`), so the text goes to the program you were using. It is drawn with
  Pillow at 4x and shown as a layered window, because Tk lines are not anti-aliased.
- **Settings, tuning and the fix window are separate processes.** Tk stays on one thread per process, and a crash in a
  window does not stop dictation.
- **The model server is tied to a job object**, so Windows ends it even if the app is killed.
- **Dependencies are few.** Clipboard, input, the mute state and shortcuts use `ctypes` or built-in Windows tools.

## Modules

| File | Role |
|---|---|
| `dictate.py` | App: recording, streaming decode, finishing, pasting, tray, command line |
| `textproc.py` | All text rules. No audio, no Windows calls, no third-party packages |
| `llm.py` | Local model server, prompts, and the checks on its output |
| `tune_ui.py`, `train_ui.py` | Voice tuning and single-word practice |
| `settings_ui.py`, `appconfig.py` | Settings window; defaults, files and shortcuts |
| `widget.py`, `icons.py` | Floating pill; icon and tray states, drawn in code |
| `keys.py`, `micstate.py` | Keyboard and mouse input; microphone mute state |
| `packs/` | Built-in word lists |

## Known weak points

- Whisper is run again on the whole open stretch after you stop, which is most of the wait on a CPU.
- Saving and restoring the clipboard handles text only. Images or files on it are lost.
- `dictate.py` holds both the engine and the tray code. Splitting them would make the engine easier to test.
