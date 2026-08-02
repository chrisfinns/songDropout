"""
Dropout — local practice server.

Pipeline:  URL or local file  ->  audio extract  ->  stem split  ->  beat grid  ->  library
The browser app talks to this over localhost. Nothing leaves the machine.

Run:  python server.py     then open http://localhost:8420
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).parent
LIBRARY = ROOT / "library"
WORK = ROOT / ".work"
LIBRARY.mkdir(exist_ok=True)
WORK.mkdir(exist_ok=True)

app = FastAPI()

# job_id -> {"state", "step", "detail", "slug", "error"}
JOBS: dict[str, dict] = {}


def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[-\s]+", "-", text)
    return text[:60] or "untitled"


def run(cmd: list[str], step_note: str, job: dict) -> None:
    job["detail"] = step_note
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(f"{step_note} failed: {' '.join(tail[-3:]) if tail else 'unknown error'}")


# ---------------------------------------------------------------- ingest

def fetch_audio(url: str, dest_dir: Path, job: dict) -> Path:
    """Extract audio to dest_dir/original.mp3 using yt-dlp."""
    job["step"] = "fetching"
    out_tpl = str(dest_dir / "original.%(ext)s")
    run(
        [
            sys.executable, "-m", "yt_dlp",
            "-x", "--audio-format", "mp3", "--audio-quality", "0",
            "--no-playlist",
            "-o", out_tpl,
            url,
        ],
        "downloading audio",
        job,
    )
    mp3 = dest_dir / "original.mp3"
    if not mp3.exists():
        raise RuntimeError("no audio file produced")
    return mp3


def fetch_title(url: str) -> str:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--no-playlist", "--print", "title", url],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return "untitled"


# ---------------------------------------------------------------- stems

def split_stems(source: Path, dest_dir: Path, job: dict) -> dict:
    """Two-stem split. Produces backing.wav (no vocals) and vocals.wav."""
    job["step"] = "splitting"
    tmp = WORK / f"demucs-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        run(
            [
                sys.executable, "-m", "demucs",
                "--two-stems=vocals",
                "-n", "htdemucs",
                "-o", str(tmp),
                str(source),
            ],
            "separating vocals from backing (this is the slow part)",
            job,
        )
        produced = list(tmp.rglob("no_vocals.wav"))
        if not produced:
            raise RuntimeError("separator produced no backing track")
        backing_src = produced[0]
        vocals_src = backing_src.parent / "vocals.wav"

        shutil.move(str(backing_src), dest_dir / "backing.wav")
        if vocals_src.exists():
            shutil.move(str(vocals_src), dest_dir / "vocals.wav")
        return {
            "backing": "backing.wav",
            "vocals": "vocals.wav" if (dest_dir / "vocals.wav").exists() else None,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- grid

def detect_grid(source: Path, job: dict) -> dict:
    """Beat times off the full mix — drums are still in it, so tracking is more reliable."""
    job["step"] = "grid"
    job["detail"] = "finding the beat"
    import librosa
    import numpy as np

    y, sr = librosa.load(str(source), mono=True)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, trim=False)
    beats = librosa.frames_to_time(beat_frames, sr=sr)
    return {
        "tempo": round(float(np.atleast_1d(tempo)[0]), 2),
        "beats": [round(float(t), 4) for t in beats],
        "duration": round(float(len(y) / sr), 3),
    }


# ---------------------------------------------------------------- job runner

def process(job_id: str, url: str | None, local_path: str | None) -> None:
    job = JOBS[job_id]
    dest_dir = None
    try:
        title = fetch_title(url) if url else Path(local_path).stem
        slug = slugify(title)
        dest_dir = LIBRARY / slug
        if dest_dir.exists():
            slug = f"{slug}-{uuid.uuid4().hex[:4]}"
            dest_dir = LIBRARY / slug
        dest_dir.mkdir(parents=True)
        job["slug"] = slug

        if url:
            original = fetch_audio(url, dest_dir, job)
        else:
            src = Path(local_path)
            if not src.exists():
                raise RuntimeError(f"no file at {local_path}")
            original = dest_dir / f"original{src.suffix.lower()}"
            shutil.copy(str(src), str(original))

        stems = split_stems(original, dest_dir, job)
        grid = detect_grid(original, job)

        meta = {
            "slug": slug,
            "title": title,
            "source": url or str(local_path),
            "original": original.name,
            "stems": stems,
            "added": time.time(),
            **grid,
        }
        (dest_dir / "meta.json").write_text(json.dumps(meta, indent=2))

        job["step"] = "done"
        job["state"] = "done"
        job["detail"] = f"{title} — {grid['tempo']} BPM, {len(grid['beats'])} beats"

    except Exception as exc:  # noqa: BLE001
        job["state"] = "error"
        job["error"] = str(exc)
        if dest_dir and dest_dir.exists():
            shutil.rmtree(dest_dir, ignore_errors=True)


class AddRequest(BaseModel):
    url: str | None = None
    path: str | None = None


@app.post("/api/add")
def add(req: AddRequest):
    if not req.url and not req.path:
        raise HTTPException(400, "give a url or a path")
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"state": "running", "step": "queued", "detail": "", "slug": None, "error": None}
    threading.Thread(target=process, args=(job_id, req.url, req.path), daemon=True).start()
    return {"job": job_id}


@app.get("/api/job/{job_id}")
def job_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "no such job")
    return JOBS[job_id]


@app.get("/api/library")
def library():
    songs = []
    for meta_file in sorted(LIBRARY.glob("*/meta.json")):
        try:
            songs.append(json.loads(meta_file.read_text()))
        except Exception:
            continue
    songs.sort(key=lambda s: s.get("added", 0), reverse=True)
    return songs


@app.delete("/api/library/{slug}")
def remove(slug: str):
    target = LIBRARY / slug
    if not target.exists() or LIBRARY not in target.resolve().parents:
        raise HTTPException(404, "not in library")
    shutil.rmtree(target, ignore_errors=True)
    return {"removed": slug}


class GridPatch(BaseModel):
    beats: list[float] | None = None
    tempo: float | None = None


@app.patch("/api/library/{slug}/grid")
def patch_grid(slug: str, patch: GridPatch):
    """Overwrite the detected grid — used when you tap the tempo in by hand."""
    meta_file = LIBRARY / slug / "meta.json"
    if not meta_file.exists():
        raise HTTPException(404, "not in library")
    meta = json.loads(meta_file.read_text())
    if patch.beats is not None:
        meta["beats"] = [round(float(b), 4) for b in patch.beats]
    if patch.tempo is not None:
        meta["tempo"] = round(float(patch.tempo), 2)
    meta_file.write_text(json.dumps(meta, indent=2))
    return meta


app.mount("/audio", StaticFiles(directory=LIBRARY), name="audio")


@app.get("/")
def index():
    # no-store so edits to the single-file front end always show up on a plain refresh
    return FileResponse(ROOT / "app" / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/app", StaticFiles(directory=ROOT / "app"), name="app")


if __name__ == "__main__":
    import uvicorn

    print("\n  Dropout running at http://localhost:8420\n")
    uvicorn.run(app, host="127.0.0.1", port=8420, log_level="warning")
