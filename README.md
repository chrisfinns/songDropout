# Dropout

A local practice tool for singing. Loads a song, strips the vocal, then cuts the backing
track to silence on the downbeat for a set number of bars. You keep singing. When the
track comes back in, you find out whether you were still in the same place it was.

Everything runs on your machine. Nothing is uploaded.

---

## Setup

```bash
cd songDropout
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

You also need `ffmpeg` on your PATH:

```bash
brew install ffmpeg          # macOS
```

The first stem separation downloads the `htdemucs` model (~300 MB). One time only.

## Run

```bash
python server.py
```

Then open **http://localhost:8420**. Use localhost rather than a LAN IP — browsers only
grant microphone access on a secure origin, and localhost counts as one.

---

## Adding songs

Paste a URL and press **Fetch and split**. The server extracts the audio, separates
vocals from backing, and runs beat detection over the full mix. Expect a few minutes
per song, mostly in the separation step. It's CPU-bound; a GPU makes it much faster
if `torch` finds one.

To use a file you already have instead of a URL:

```bash
curl -X POST localhost:8420/api/add -H 'Content-Type: application/json' \
  -d '{"path": "/Users/you/Music/whatever.mp3"}'
```

---

## Setting the grid

Beat detection finds the pulse reliably. What it can't reliably tell you is which pulse
is beat 1. That's a two-second job by ear:

1. Press **Play**.
2. Press **Tap bar 1** on a downbeat you're sure about.
3. If it feels slightly early or late, adjust **Nudge** by ±10–20 ms.

The bar ribbon updates live. Hollow blocks outlined in rose are the silent bars.

Songs that change tempo will drift, since the grid is built from detected beats rather
than a fixed BPM — detection usually tracks moderate drift fine, but a hard tempo change
mid-song will need the section practiced on its own via **Start at bar**.

---

## Practising

| Control | What it does |
|---|---|
| Play bars / Silent bars | The cycle. 4 and 2 is a gentle start. 4 and 8 is the real test. |
| Lead-in bars | How far into the song before the first dropout. Give yourself the intro. |
| Count-in bars | Clicks before the track starts. |
| Vocal guide | The original vocal, as a reference. **0 is the honest setting.** |
| Click | `Only during silence` is training wheels. Turn it off once four bars are comfortable. |
| Start at bar | Drill one section instead of the whole song. |

Press **Record take** instead of Play to capture yourself. Space bar toggles play/stop.

### Two things that will otherwise ruin your takes

**Monitor through your interface, not the browser.** Direct/hardware monitoring only.
Routing your voice back through the browser adds tens of milliseconds of delay, and you
will sing behind and flat trying to compensate.

**Set the recording offset once.** Browser record path has a round-trip delay that is
real but consistent. To measure it: enable the click, record a few bars, open the take,
and see how far the clicks sit behind where they should be. Type that number into
**Recording offset**. It's stored with each take so you know how to align it later.

---

## Reviewing

**Save take** drops a `.webm` next to your downloads. To see the drift rather than just
hear it, drop the take and `library/<song>/backing.wav` into any editor on two tracks and
line up the start. The silent bars are where the story is: check whether you were still
locked at the top of bar 2 and where exactly you started sliding.

---

## Files

```
server.py            ingest, separation, beat detection, library API
app/index.html       the whole front end — no build step, edit it directly
library/<slug>/      original.mp3, backing.wav, vocals.wav, meta.json
```

`meta.json` holds the detected tempo and every beat time in seconds. If you ever want to
hand-correct a grid, `PATCH /api/library/<slug>/grid` takes a replacement beat list.

---

## Note on sources

Pulling audio from streaming sites is against their terms of service. Point this at
files you already own where you can — the `path` option above skips the download step
entirely and everything downstream works the same.
