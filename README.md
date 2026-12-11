<img src="web/soni2-logo.svg" alt="Soni2" width="220">

# Soni2 Audio Quality

[![tests](https://github.com/Med00amine/Soni2-Audio-Quality/actions/workflows/tests.yml/badge.svg)](https://github.com/Med00amine/Soni2-Audio-Quality/actions/workflows/tests.yml)

Drop in a talking book from any supplier. It listens to every minute, shows what is wrong, lets you hear each problem next to its sentence, and gives you back a corrected copy.

[Manual en español](README.es.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/result-dark.png">
  <img src="docs/result-light.png" alt="A book with 29 errors: the whole recording as a strip of sound with the faults marked under it, the list of errors on the left and the text of the book on the right">
</picture>

## Why I built it

Blind readers use DAISY books, where the text and the voice are tied together sentence by sentence. A book like that is a pile of XML files that point at each other and at the right second of the right MP3. When one of those pointers is off, the player skips a pause, cuts a word or goes silent. It doesn't tell anyone. The reader just loses a piece of the book.

The official validator checks the XML. It doesn't listen. So somebody has to sit through hours of audio, or the mistakes go out.

I was already working on [Soni2](https://github.com/Med00amine/Soni2), which produces these books, and needed something that could judge any book, including ones made by other people's tools. This is that tool. The interface is in Spanish because the people who use it are.

## What it does

1. **Takes whatever you were sent.** A folder, a ZIP, or a folder with a ZIP inside. It works out whether it is DAISY 3, DAISY 2.02, EPUB 3 with audio, or only a pile of MP3s.
2. **Listens to all of it.** Every file is decoded once and reduced to its loudness every 10 ms. Voice, silence, volume jumps and damaged frames are read from there.
3. **Explains what it found.** 54 checks, each with what is wrong, why it matters to the reader and how to fix it.
4. **Corrects it.** The safe fixes go in one click, after showing you the list. Cuts, text, index and book data can be fixed by hand. Every change can be undone, back to the original files byte for byte.

| Adjusting one sentence | Seeing the fixes before applying them |
|:---:|:---:|
| <img src="docs/editor.png" alt="The waveform around one sentence, with handles to move where it begins and ends, its text, and a form to mark what sounds wrong"> | <img src="docs/plan.png" alt="A dialog listing every automatic correction before it is made"> |

## Does it work?

These are real books, not samples made to look good.

| Book | Found | After the one-click fix |
|---|---|---|
| *Cuentos de la Selva*, 2 h 5 min | 29 errors | 2, both missing data that a person has to type in |
| A short test book, 6 min | 21 errors | 1, the publication date |
| A professionally read book, 11.7 h, 499 audio files | 2 errors | not corrected |

With the publisher and the date filled in, the corrected *Cuentos de la Selva* passes ZedVal, the DAISY Consortium's validator, with 0 failures.

The 11.7 hour book takes about a minute and a half on my PC. One of its two errors is a sentence that is written in the book and has no voice at all.

## Things that were harder than they look

**The browser was lying about where it was.** I clicked at 1:06 and landed at 1:01. The MP3s had a variable bitrate and no index, so the browser guesses where a given second is, and guesses wrong. In a tool for judging cuts that is fatal: you would be fixing the wrong spot. For those files the server now makes an exact WAV copy just for listening. The book itself is left alone.

**Finding missing words without understanding any.** There is no speech recognition here. Instead it measures how fast the voice reads across the whole book, and flags the sentences that are far too quick or too slow for their length. If a sentence of 120 letters takes one second, something was skipped.

**Fixing without breaking.** Moving one cut changes the running totals of every file after it. All new files are built before any is written, each one is parsed again before it replaces the old one, and a backup is kept per change. One of the tests corrects a broken book, undoes everything, and compares the files byte for byte.

**A screen for people who may not see it well.** The type is Atkinson Hyperlegible, drawn by the Braille Institute. Errors and warnings differ in shape as well as colour. Everything can be reached with the keyboard, results are announced to screen readers, and it works on a phone.

<p align="center"><img src="docs/phone.png" alt="The same book on a phone, in dark mode" width="280"></p>

## Try it

On Windows, with Python 3.11 or later, double-click `Abrir Soni2 Audio Quality.bat`. The first time it installs what it needs.

Anywhere else:

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m audio_quality.server --open
```

It opens at <http://localhost:8040>. Nothing leaves your computer, and no paid service or API key is involved.

There is a command line too, handy for checking many books:

```bash
python -m audio_quality book.zip --fix --audio --out corrected.zip
```

It exits with 0 when the book has no errors.

## How it is put together

```mermaid
flowchart LR
    A[Folder or ZIP] --> B[intake]
    B --> C[book<br>one model for<br>every format]
    B --> D[sound<br>level every 10 ms]
    C --> E[checks]
    D --> E
    E --> F[Web page<br>and report]
    F --> G[fixes]
    G --> C
    G --> H[Corrected ZIP]
```

| File | What it does |
|---|---|
| [`intake.py`](audio_quality/intake.py) | Unpacks what arrived and finds the book inside |
| [`book.py`](audio_quality/book.py) | Reads every format into the same model, so each check is written once |
| [`sound.py`](audio_quality/sound.py), [`mp3.py`](audio_quality/mp3.py) | Decode and measure the audio |
| [`checks.py`](audio_quality/checks.py), [`catalogue.py`](audio_quality/catalogue.py) | The checks, and their explanations |
| [`fixes.py`](audio_quality/fixes.py) | The corrections |
| [`store.py`](audio_quality/store.py) | Books, history and undo |
| [`server.py`](audio_quality/server.py) | The web API |
| [`web/`](web) | The page: plain JavaScript modules, no framework, no build step |

Python, FastAPI, lxml, NumPy and ffmpeg. The tests build their own small books, with generated noise in place of a voice, so they run anywhere:

```bash
python -m pytest
```

## What it can't do

- It doesn't know whether the voice said the right word. It tells you where to listen; a person still has to.
- It only corrects DAISY 3. The other formats are checked, and so far DAISY 2.02 and EPUB 3 with audio have only been tried on books made for the tests.
- It has no accounts. It runs on your own computer and should not be put on the internet as it is.
- It doesn't replace ZedVal. Run both before delivering a book.

## Credits

Made by [Amine](https://github.com/Med00amine). The typeface is [Atkinson Hyperlegible](https://www.brailleinstitute.org/freefont/), under the [SIL Open Font License](web/fonts/LICENSE.txt). *Cuentos de la Selva* is by Horacio Quiroga and is in the public domain.
