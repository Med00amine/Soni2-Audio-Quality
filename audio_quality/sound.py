"""Listen to every audio file once and keep what the checks need.

Each file is decoded a single time with ffmpeg and reduced to its level every
10 ms. From that envelope come its length, the silence at its edges, whether a
stretch holds voice, whether a cut falls in the middle of a word, and the
waveform drawn on screen. The result is cached beside the book, so checking
again after a correction only listens to the files that changed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import mp3

RATE = 16000
STEP_MS = 10
_STEP = RATE * STEP_MS // 1000
FLOOR = -100
CACHE_VERSION = 2


def ffmpeg() -> str | None:
    """ffmpeg from FFMPEG_PATH, the PATH, or the copy the imageio-ffmpeg package brings."""
    configured = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")
    if configured:
        return configured
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


@dataclass
class Sound:
    path: str
    ms: int = 0
    eof_ms: int | None = None  # where a tool that trusts the first frame puts the end
    codec: str = ""
    rates: tuple = ()
    channels: tuple = ()
    kbps: tuple = ()
    header: str | None = None
    errors: tuple = ()
    peak_db: float = FLOOR
    clipped: float = 0.0
    level: np.ndarray | None = None  # dBFS every 10 ms
    decoded: bool = False
    speech_db: float = FLOOR
    threshold: float = -45.0

    def __post_init__(self) -> None:
        if self.level is not None and len(self.level):
            self.speech_db = float(np.percentile(self.level, 90))
            # Voice is what stands within 28 dB of this file's own loud parts, so a
            # quietly recorded provider is measured by the same yardstick.
            self.threshold = float(np.clip(self.speech_db - 28, -60, -38))
            self.voiced = self.level > self.threshold
        else:
            self.voiced = np.zeros(0, dtype=bool)

    def _range(self, begin: int, end: int) -> slice:
        return slice(max(0, round(begin / STEP_MS)), max(0, round(end / STEP_MS)))

    def voice_ms(self, begin: int, end: int) -> int:
        """Milliseconds with voice between two moments."""
        return int(self.voiced[self._range(begin, end)].sum()) * STEP_MS

    def cut_in_voice(self, at: int) -> bool:
        """True when the voice goes on without a pause right through this moment."""
        near = self.voiced[self._range(at - 120, at + 120)]
        return len(near) >= 20 and bool(near.all())

    @property
    def lead_ms(self) -> int:
        found = np.flatnonzero(self.voiced)
        return int(found[0]) * STEP_MS if len(found) else self.ms

    @property
    def tail_ms(self) -> int:
        found = np.flatnonzero(self.voiced)
        return max(0, self.ms - (int(found[-1]) + 1) * STEP_MS) if len(found) else self.ms

    def silences(self, minimum_ms: int) -> list[tuple[int, int]]:
        """Silences at least this long between the first and the last voice."""
        found = np.flatnonzero(self.voiced)
        if len(found) < 2:
            return []
        jumps = np.flatnonzero(np.diff(found) * STEP_MS > minimum_ms)
        return [((int(found[i]) + 1) * STEP_MS, int(found[i + 1]) * STEP_MS) for i in jumps]

    def wave(self, begin: int, end: int, points: int = 600) -> list[float]:
        """Heights from 0 to 1 to draw this stretch."""
        if self.level is None:
            return []
        part = self.level[self._range(begin, end)]
        if not len(part):
            return []
        groups = np.array_split(part, min(points, len(part)))
        return [round(float(np.clip((group.max() + 60) / 60, 0, 1)), 3) for group in groups]


def _decode(executable: str, file: Path) -> tuple[np.ndarray | None, int, int, int, str]:
    process = subprocess.Popen(
        [executable, "-hide_banner", "-nostats", "-v", "error", "-nostdin", "-i", str(file),
         "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    levels, samples, peak, clipped, rest = [], 0, 0, 0, b""
    assert process.stdout is not None
    while block := process.stdout.read(_STEP * 2 * 3000):
        block = rest + block
        usable = len(block) - len(block) % (_STEP * 2)
        rest = block[usable:]
        part = np.frombuffer(block[:usable], dtype="<i2").astype(np.float32)
        if len(part):
            samples += len(part)
            size = np.abs(part)
            peak, clipped = max(peak, int(size.max())), clipped + int((size >= 32700).sum())
            power = np.mean(part.reshape(-1, _STEP) ** 2, axis=1)
            levels.append(10 * np.log10(np.maximum(power, 1e-3) / 32768 ** 2))
    samples += len(rest) // 2
    assert process.stderr is not None
    message = process.stderr.read().decode("utf-8", "replace").strip()
    process.wait()
    if not levels:
        return None, 0, 0, 0, message or "sin audio"
    return np.maximum(np.concatenate(levels), FLOOR).astype(np.float32), samples, peak, clipped, message


def listen(path: str, file: Path, cache: Path | None = None) -> Sound:
    stat = file.stat()
    key = hashlib.sha1(f"{CACHE_VERSION}|{path}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
    stored = cache / f"{key}.npz" if cache else None
    if stored and stored.is_file():
        try:
            with np.load(stored, allow_pickle=False) as saved:
                return Sound(path=path, level=saved["level"] if saved["level"].size else None,
                             **json.loads(str(saved["facts"])))
        except (OSError, ValueError, KeyError):
            stored.unlink(missing_ok=True)
    facts: dict = {"codec": file.suffix.lower().lstrip(".")}
    if facts["codec"] == "mp3":
        stream = mp3.inspect(file.read_bytes())
        facts |= {"ms": int(stream["seconds"] * 1000), "header": stream["header"], "rates": stream["rates"],
                  "eof_ms": int(stream["estimate"] * 1000) if stream["estimate"] is not None else None,
                  "channels": stream["channels"], "kbps": stream["kbps"], "errors": stream["errors"]}
    level, executable = None, ffmpeg()
    if executable:
        level, samples, peak, clipped, _message = _decode(executable, file)
        if level is None:
            facts["errors"] = sorted({*facts.get("errors", []), "undecodable"})
        else:
            facts["decoded"] = True
            decoded_ms = samples * 1000 // RATE
            # The frame count is exact for a sound MP3; the decoder decides for
            # everything else and whenever the two disagree.
            if abs(decoded_ms - facts.get("ms", -10_000)) > 60:
                facts["ms"] = decoded_ms
            facts["peak_db"] = round(float(20 * np.log10(max(peak, 1) / 32768)), 2)
            facts["clipped"] = clipped / max(1, samples)
    if stored:
        stored.parent.mkdir(parents=True, exist_ok=True)
        temporary = stored.with_suffix(".tmp.npz")
        np.savez_compressed(temporary, level=level if level is not None else np.zeros(0, np.float32),
                            facts=json.dumps(facts))
        temporary.replace(stored)
    return Sound(path=path, level=level, **facts)


def listen_all(files: dict[str, Path], cache: Path | None = None, progress=None) -> dict[str, Sound]:
    """Every file, several at a time; ``progress(done, total)`` after each."""
    result: dict[str, Sound] = {}
    with ThreadPoolExecutor(max_workers=max(2, min(8, (os.cpu_count() or 4) - 1))) as pool:
        for done, sound in enumerate(pool.map(lambda item: listen(*item, cache), files.items()), 1):
            result[sound.path] = sound
            if progress:
                progress(done, len(files))
    return result


def listening_copy(source: Path, target: Path) -> None:
    """The same sound where any moment can be found exactly, for the ear of the person who checks."""
    executable = ffmpeg()
    if not executable:
        raise RuntimeError("Hace falta ffmpeg para escuchar este audio.")
    temporary = target.with_suffix(".tmp")
    done = subprocess.run([executable, "-hide_banner", "-v", "error", "-nostdin", "-y", "-i", str(source), "-map", "0:a:0",
                           "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", str(temporary)], capture_output=True)
    if not temporary.is_file() or temporary.stat().st_size < 100:
        raise RuntimeError("No se pudo abrir el audio: " + done.stderr.decode("utf-8", "replace")[:200])
    temporary.replace(target)


def reencode(source: Path, target: Path, *, rate: int, channels: int, kbps: int, gain_db: float = 0.0,
             lead_ms: int = 0, tail_ms: int = 0) -> None:
    """One encode to constant bitrate, with the silence and the volume asked for."""
    executable = ffmpeg()
    if not executable:
        raise RuntimeError("Hace falta ffmpeg para convertir el audio.")
    filters = []
    if gain_db:
        filters.append(f"volume={gain_db:.2f}dB")
    if lead_ms:
        filters.append(f"adelay={lead_ms}:all=1")
    if tail_ms:
        filters.append(f"apad=pad_dur={tail_ms / 1000:.3f}")
    command = [executable, "-hide_banner", "-v", "error", "-nostdin", "-y", "-i", str(source), "-map", "0:a:0"]
    command += ["-af", ",".join(filters)] if filters else []
    command += ["-ar", str(rate), "-ac", str(channels), "-c:a", "libmp3lame", "-b:a", f"{kbps}k",
                "-map_metadata", "-1", "-f", "mp3", str(target)]
    done = subprocess.run(command, capture_output=True)
    if done.returncode or not target.is_file():
        raise RuntimeError("No se pudo convertir el audio: " + done.stderr.decode("utf-8", "replace")[:200])
