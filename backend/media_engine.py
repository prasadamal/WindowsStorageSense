"""
Media engine for the built-in player: makes any video or audio file playable
in the app's Chromium-based UI, using the bundled FFmpeg.

Three ways to play a file, chosen by the UI from ``probe()``:

* direct     the file is served as-is (MP4/WebM/MP3/FLAC... with codecs the
             UI can decode). Native seeking.
* remux      the video stream is copied unchanged into fragmented MP4 and only
             the audio is converted if needed (MKV/AVI/TS with H.264/HEVC/AV1
             video, AC-3/DTS audio...). Almost no CPU.
* transcode  video is re-encoded to H.264 (GPU encoder when available), for
             codecs the UI cannot decode (MPEG-2, VC-1, WMV, Xvid, 10-bit
             H.264...) or to burn in picture-based / styled subtitles.

Streamed modes seek by restarting FFmpeg at the new position; the UI adds
that offset to the element's clock.

Subtitles: text tracks (SRT/ASS/SSA/WebVTT/mov_text...) and external
subtitle files are converted to WebVTT and drawn by the UI; picture-based
tracks (PGS, VobSub, DVB) and styled ASS can be burned in.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

from safety import app_data_dir
import drives
from tools import IS_WINDOWS, no_window_flags, require_tool

logger = logging.getLogger("storageSense.media")

TEXT_SUB_CODECS = frozenset({
    "subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer",
    "subviewer1", "sami", "realtext", "jacosub", "mpl2", "pjs", "stl", "vplayer", "eia_608",
})
BITMAP_SUB_CODECS = frozenset({"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext"})
STYLED_SUB_CODECS = frozenset({"ass", "ssa"})

# Audio codecs the UI can decode inside fragmented MP4; others are converted.
COPYABLE_AUDIO = frozenset({"aac", "mp3", "opus", "flac"})
LOSSLESS_AUDIO = frozenset({"flac", "alac", "ape", "wavpack", "tta", "truehd", "mlp", "tak",
                            "dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar", "dsd_msbf_planar"})
LOSSLESS_PREFIXES = ("pcm_",)

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".smi", ".sami", ".txt")

PROBE_TIMEOUT = 30
MAX_STREAMS = 3
# fftools seeks 3/23 s before the requested time when a stream has B-frames.
KEYFRAME_SEEK_NUDGE = 0.14


def _run(args: list[str], timeout: float, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, capture_output=True, timeout=timeout, text=not binary,
        encoding=None if binary else "utf-8", errors=None if binary else "replace",
        creationflags=no_window_flags(), stdin=subprocess.DEVNULL,
    )


def _file_key(path: str) -> tuple:
    st = os.stat(path)
    return (os.path.abspath(path), st.st_size, int(st.st_mtime))


def _cache_dir(*parts: str) -> Path:
    d = Path(app_data_dir()).joinpath("cache", *parts)
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------

def _fraction(value: Optional[str]) -> Optional[float]:
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return float(num) / float(den) if float(den) else None
        return float(value)
    except ValueError:
        return None


def _float(value) -> Optional[float]:
    try:
        f = float(value)
        return f if f == f else None  # NaN
    except (TypeError, ValueError):
        return None


def _bit_depth(stream: dict) -> int:
    raw = stream.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    m = re.search(r"p(\d\d)", stream.get("pix_fmt", "") or "")
    return int(m.group(1)) if m else 8


def _rotation(stream: dict) -> int:
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                return int(round(float(sd["rotation"]))) % 360
            except (TypeError, ValueError):
                pass
    try:
        return int(stream.get("tags", {}).get("rotate", 0)) % 360
    except (TypeError, ValueError):
        return 0


def _tags(obj: dict) -> dict:
    return {str(k).lower(): v for k, v in (obj.get("tags") or {}).items()}


def _summarize(path: str, data: dict) -> dict:
    fmt = data.get("format", {}) or {}
    video, audio, subs = [], [], []
    counters = {"video": 0, "audio": 0, "subtitle": 0}
    for s in data.get("streams", []) or []:
        ctype = s.get("codec_type")
        if ctype not in counters:
            continue
        ordinal = counters[ctype]
        counters[ctype] += 1
        tags = _tags(s)
        disp = s.get("disposition", {}) or {}
        base = {
            "index": s.get("index"),
            "ord": ordinal,
            "codec": s.get("codec_name") or "unknown",
            "codec_long": s.get("codec_long_name") or "",
            "language": tags.get("language", ""),
            "title": tags.get("title", ""),
            "default": bool(disp.get("default")),
        }
        if ctype == "video":
            base.update({
                "profile": s.get("profile") or "",
                "width": s.get("width"),
                "height": s.get("height"),
                "fps": _fraction(s.get("avg_frame_rate")) or _fraction(s.get("r_frame_rate")),
                "pix_fmt": s.get("pix_fmt") or "",
                "bit_depth": _bit_depth(s),
                "hdr": (s.get("color_transfer") or "") in ("smpte2084", "arib-std-b67"),
                "color_transfer": s.get("color_transfer") or "",
                "rotation": _rotation(s),
                "attached_pic": bool(disp.get("attached_pic")),
            })
            video.append(base)
        elif ctype == "audio":
            base.update({
                "channels": s.get("channels") or 2,
                "channel_layout": s.get("channel_layout") or "",
                "sample_rate": int(s.get("sample_rate") or 0) or None,
                "bit_rate": int(s.get("bit_rate") or 0) or None,
            })
            audio.append(base)
        else:
            codec = base["codec"]
            base.update({
                "forced": bool(disp.get("forced")),
                "hearing_impaired": bool(disp.get("hearing_impaired")),
                "text": codec in TEXT_SUB_CODECS,
                "bitmap": codec in BITMAP_SUB_CODECS,
                "styled": codec in STYLED_SUB_CODECS,
            })
            subs.append(base)

    real_video = [v for v in video if not v["attached_pic"]]
    duration = _float(fmt.get("duration"))
    if duration is None:
        durations = [_float(s.get("duration")) for s in data.get("streams", []) or []]
        durations = [d for d in durations if d]
        duration = max(durations) if durations else None

    chapters = []
    for c in data.get("chapters", []) or []:
        start, end = _float(c.get("start_time")), _float(c.get("end_time"))
        if start is None:
            continue
        chapters.append({"start": start, "end": end, "title": _tags(c).get("title", "")})

    st = os.stat(path)
    return {
        "path": path,
        "name": os.path.basename(path),
        "size": st.st_size,
        "modified": st.st_mtime,
        "kind": "video" if real_video else "audio",
        "container": fmt.get("format_name", ""),
        "container_long": fmt.get("format_long_name", ""),
        "duration": duration,
        "bit_rate": int(fmt.get("bit_rate") or 0) or None,
        "tags": _tags(fmt),
        "video": real_video,
        "cover": next((v["index"] for v in video if v["attached_pic"]), None),
        "audio": audio,
        "subtitles": subs,
        "chapters": chapters,
    }


@lru_cache(maxsize=128)
def _probe_cached(key: tuple) -> dict:
    path = key[0]
    result = _run([require_tool("ffprobe"), "-v", "error", "-print_format", "json",
                   "-show_format", "-show_streams", "-show_chapters", "-i", path],
                  timeout=PROBE_TIMEOUT)
    if result.returncode != 0:
        raise MediaError(result.stderr.strip().splitlines()[-1] if result.stderr.strip()
                         else "This file could not be read as audio or video")
    return _summarize(path, json.loads(result.stdout or "{}"))


def probe(path: str) -> dict:
    info = dict(_probe_cached(_file_key(path)))
    info["external_subtitles"] = external_subtitles(path)
    return info


class MediaError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# External subtitle files
# ---------------------------------------------------------------------------

def external_subtitles(path: str) -> list[dict]:
    """Subtitle files next to the video whose name starts with the video's name."""
    folder = os.path.dirname(path) or "."
    stem = os.path.splitext(os.path.basename(path))[0].casefold()
    found = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
    except OSError:
        return []
    names = {e.name.casefold() for e in entries}
    for entry in entries:
        lower = entry.name.casefold()
        ext = os.path.splitext(lower)[1]
        if ext not in SUBTITLE_EXTS or not lower.startswith(stem) or not entry.is_file():
            continue
        if ext == ".txt" and lower != stem + ".txt":
            continue
        if ext == ".sub" and (os.path.splitext(lower)[0] + ".idx") in names:
            continue  # VobSub pictures, not text
        label = entry.name[len(stem):-len(ext)].strip(" ._-") or ext[1:].upper()
        found.append({"path": entry.path, "name": entry.name, "label": label})
    return found


def _decode_text(data: bytes) -> str:
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    legacy = _legacy_codepage()
    try:
        import codecs
        from charset_normalizer import from_bytes
        matches = from_bytes(data)
        # Short texts are ambiguous between code pages; when the PC's own
        # code page is a plausible match, it is almost always the right one.
        for m in matches:
            if codecs.lookup(m.encoding).name == codecs.lookup(legacy).name:
                return data.decode(legacy, errors="replace")
        best = matches.best()
        if best is not None:
            return str(best)
    except Exception:  # pragma: no cover - optional dependency
        pass
    return data.decode(legacy, errors="replace")


def _legacy_codepage() -> str:
    """The Windows ANSI code page (cp1252 in Western Europe/US, cp1251 Cyrillic...)."""
    if IS_WINDOWS:
        try:
            import locale
            enc = locale.getencoding()
            if enc and enc.lower().startswith("cp"):
                return enc
        except Exception:
            pass
    return "cp1252"


def subtitle_file_vtt(path: str) -> str:
    """Convert a subtitle file (any common format and encoding) to WebVTT."""
    with open(path, "rb") as f:
        text = _decode_text(f.read(20 * 1024 * 1024))
    ext = os.path.splitext(path)[1].lower()
    if ext == ".vtt" and text.lstrip("﻿").startswith("WEBVTT"):
        return text
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in" + (ext if ext != ".txt" else ".srt"))
        with open(src, "w", encoding="utf-8") as f:
            f.write(text)
        result = _run([require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin",
                       "-i", src, "-f", "webvtt", "pipe:1"], timeout=60)
    if result.returncode != 0 or "WEBVTT" not in result.stdout[:20]:
        raise MediaError("This subtitle file could not be read")
    return result.stdout


# ---------------------------------------------------------------------------
# Embedded subtitles: extracted once per file, all text tracks in one pass
# ---------------------------------------------------------------------------

_sub_jobs: dict[str, threading.Event] = {}
_sub_errors: dict[str, str] = {}
_sub_lock = threading.Lock()


def _sub_folder(path: str) -> Path:
    digest = hashlib.sha1(repr(_file_key(path)).encode()).hexdigest()[:20]
    return _cache_dir("subtitles", digest)


def _extract_all_text_subs(path: str, folder: Path, ordinals: list[int], done: threading.Event, key: str):
    try:
        args = [require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-i", path]
        for o in ordinals:
            args += ["-map", f"0:s:{o}", "-c:s", "webvtt", "-f", "webvtt", str(folder / f"{o}.vtt.part")]
        result = _run(args, timeout=3600)
        for o in ordinals:
            part = folder / f"{o}.vtt.part"
            if part.exists():
                part.replace(folder / f"{o}.vtt")
        if result.returncode != 0:
            _sub_errors[key] = (result.stderr or "").strip()[-300:] or "extraction failed"
    except Exception as exc:  # pragma: no cover
        _sub_errors[key] = str(exc)
    finally:
        done.set()


def embedded_subtitle_vtt(path: str, ordinal: int, wait: float = 25.0) -> Optional[str]:
    """WebVTT for text subtitle track *ordinal*, or None if still extracting."""
    info = probe(path)
    track = next((s for s in info["subtitles"] if s["ord"] == ordinal), None)
    if track is None:
        raise MediaError("No such subtitle track")
    if not track["text"]:
        raise MediaError("This subtitle track is made of pictures; choose it to burn it into the video")
    folder = _sub_folder(path)
    target = folder / f"{ordinal}.vtt"
    if target.exists():
        return target.read_text(encoding="utf-8", errors="replace")
    key = str(folder)
    with _sub_lock:
        done = _sub_jobs.get(key)
        if done is None or (done.is_set() and not target.exists() and key not in _sub_errors):
            done = threading.Event()
            _sub_jobs[key] = done
            _sub_errors.pop(key, None)
            ordinals = [s["ord"] for s in info["subtitles"] if s["text"]]
            threading.Thread(target=_extract_all_text_subs,
                             args=(path, folder, ordinals, done, key), daemon=True).start()
    done.wait(wait)
    if target.exists():
        return target.read_text(encoding="utf-8", errors="replace")
    if done.is_set():
        raise MediaError(_sub_errors.get(key, "Subtitle extraction failed"))
    return None


# ---------------------------------------------------------------------------
# Encoders and filters available in this FFmpeg build
# ---------------------------------------------------------------------------

_HW_ENCODERS = [
    ("h264_nvenc", ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0"]),
    ("h264_qsv", ["-preset", "veryfast", "-global_quality", "23"]),
    ("h264_amf", ["-quality", "speed", "-rc", "cqp", "-qp_i", "21", "-qp_p", "23"]),
]
_SW_ENCODER = ("libx264", ["-preset", "veryfast", "-crf", "21", "-profile:v", "high"])
_encoder_lock = threading.Lock()
_encoder: Optional[tuple[str, list[str]]] = None


def _encoder_works(name: str) -> bool:
    try:
        r = _run([require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin",
                  "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2:r=25",
                  "-frames:v", "3", "-c:v", name, "-f", "null", "-"], timeout=20)
        return r.returncode == 0
    except Exception:
        return False


def video_encoder() -> tuple[str, list[str]]:
    """The H.264 encoder to use: the first GPU encoder that works, else libx264."""
    global _encoder
    with _encoder_lock:
        if _encoder is None:
            forced = os.environ.get("WSS_VIDEO_ENCODER")
            candidates = [e for e in _HW_ENCODERS if e[0] == forced] if forced else _HW_ENCODERS
            _encoder = next((e for e in candidates if _encoder_works(e[0])), _SW_ENCODER)
            logger.info("Video encoder: %s", _encoder[0])
        return _encoder


@lru_cache(maxsize=1)
def _filters() -> frozenset[str]:
    r = _run([require_tool("ffmpeg"), "-hide_banner", "-filters"], timeout=20)
    names = set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[TSC.|]{2,3}", parts[0]):
            names.add(parts[1])
    return frozenset(names)


def has_filter(name: str) -> bool:
    try:
        return name in _filters()
    except Exception:
        return False


def capabilities() -> dict:
    enc = video_encoder()
    return {
        "encoder": enc[0],
        "hardware_encoder": enc[0] != _SW_ENCODER[0],
        "hdr_tonemap": has_filter("zscale") and has_filter("tonemap"),
        "styled_subtitles": has_filter("subtitles"),
    }


# ---------------------------------------------------------------------------
# Streaming
# ---------------------------------------------------------------------------

def keyframe_at_or_before(path: str, t: float) -> float:
    """Time of the last video keyframe at or before *t* (for stream copying)."""
    if t <= 0.5:
        return 0.0
    info = probe(path)
    if not info["video"]:
        return t
    window_start = max(0.0, t - 20)
    r = _run([require_tool("ffprobe"), "-v", "error", "-select_streams",
              f"v:{info['video'][0]['ord']}", "-skip_frame", "nokey",
              "-show_entries", "frame=pts_time,best_effort_timestamp_time", "-of", "csv=p=0",
              "-read_intervals", f"{window_start:.3f}%{t + 0.05:.3f}", path], timeout=30)
    best = None
    for line in r.stdout.splitlines():
        for part in line.split(","):
            v = _float(part)
            if v is not None and v <= t + 0.001 and (best is None or v > best):
                best = v
    return best if best is not None else window_start


def filter_escape(path: str) -> str:
    """Escape a file path for use as a filter option value inside -vf / -filter_complex."""
    p = path.replace("\\", "/")
    # Level 1: option value. Level 2: filtergraph.
    p = p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    for ch in "\\'[],;":
        p = p.replace(ch, "\\" + ch)
    return p


def _tonemap_chain() -> str:
    return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")


def build_stream_command(
    path: str,
    *,
    mode: str,
    start: float = 0.0,
    video_ord: Optional[int] = None,
    audio_ord: Optional[int] = None,
    burn_sub_ord: Optional[int] = None,
    max_height: Optional[int] = None,
) -> tuple[list[str], str]:
    """FFmpeg command line that writes a fragmented MP4 to stdout, and its media type."""
    info = probe(path)
    if mode not in ("remux", "transcode", "audio"):
        raise MediaError("Unknown playback mode")
    ffmpeg = require_tool("ffmpeg")

    video = None
    if mode != "audio" and info["video"]:
        video = next((v for v in info["video"] if v["ord"] == video_ord), info["video"][0])
    audio = None
    if info["audio"]:
        audio = next((a for a in info["audio"] if a["ord"] == audio_ord),
                     next((a for a in info["audio"] if a["default"]), info["audio"][0]))
    burn = None
    if burn_sub_ord is not None:
        burn = next((s for s in info["subtitles"] if s["ord"] == burn_sub_ord), None)
        if burn is not None:
            mode = "transcode"  # burning in needs re-encoding
    if video is None and audio is None:
        raise MediaError("This file has nothing to play")

    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if mode == "remux" and video is not None and start > 0:
        # Copied video must start on a keyframe: the stream starts at the last
        # keyframe at or before *start* (the UI asks /view/keyframe for it).
        # FFmpeg seeks ~0.13 s early for files with B-frames, which would land
        # on the keyframe before; aim just past ours instead.
        keyframe = keyframe_at_or_before(path, start)
        args += ["-ss", f"{keyframe + KEYFRAME_SEEK_NUDGE:.3f}", "-noaccurate_seek"]
    elif start > 0:
        args += ["-ss", f"{start:.3f}"]
    if mode == "remux":
        args += ["-fflags", "+genpts"]
    args += ["-i", path]
    if start > 0 and mode == "audio":
        args += ["-ss", "0"]  # copied audio: drop frames before the seek point

    filters: list[str] = []
    filter_complex = None
    if video is not None:
        if mode == "remux":
            args += ["-map", f"0:{video['index']}", "-c:v", "copy"]
            if video["codec"] == "hevc":
                args += ["-tag:v", "hvc1"]
        else:
            if video["hdr"] and has_filter("zscale") and has_filter("tonemap"):
                filters.append(_tonemap_chain())
            enc_name, enc_args = video_encoder()
            limit = max_height or (2160 if enc_name != _SW_ENCODER[0] else 1080)
            if (video.get("height") or 0) > limit:
                filters.append(f"scale=-2:{limit}")
            filters.append("format=yuv420p")
            chain = ",".join(filters)
            if burn is not None and burn["bitmap"]:
                filter_complex = (f"[0:{video['index']}][0:{burn['index']}]"
                                  f"overlay=(main_w-overlay_w)/2:main_h-overlay_h,{chain}[v]")
                args += ["-filter_complex", filter_complex, "-map", "[v]"]
            else:
                if burn is not None:
                    chain = (f"subtitles=filename={filter_escape(path)}:si={burn['ord']},") + chain
                args += ["-map", f"0:{video['index']}", "-vf", chain]
            fps = video.get("fps") or 25
            args += ["-c:v", enc_name, *enc_args, "-g", str(int(round(fps * 2))),
                     "-force_key_frames", "expr:gte(t,n_forced*2)"]

    if audio is not None:
        args += ["-map", f"0:{audio['index']}"]
        codec = audio["codec"]
        if codec in COPYABLE_AUDIO and audio["channels"] <= 8:
            args += ["-c:a", "copy"]
        elif mode == "audio" and (codec in LOSSLESS_AUDIO or codec.startswith(LOSSLESS_PREFIXES)):
            args += ["-c:a", "flac", "-sample_fmt", "s32" if (audio.get("sample_rate") or 0) > 48000 else "s16"]
        else:
            channels = min(audio["channels"] or 2, 6)
            channels = 6 if channels > 2 else 2
            args += ["-c:a", "aac", "-ac", str(channels), "-b:a", "384k" if channels == 6 else "192k"]

    frag = ["-movflags", "frag_keyframe+empty_moov+default_base_moof"]
    if video is None:
        frag = ["-movflags", "empty_moov+default_base_moof", "-frag_duration", "1000000"]
    args += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
             "-max_muxing_queue_size", "4096", *frag, "-f", "mp4", "pipe:1"]
    return args, ("video/mp4" if video is not None else "audio/mp4")


class StreamProcess:
    """A running FFmpeg; at most MAX_STREAMS at once (oldest is stopped)."""

    _active: list["StreamProcess"] = []
    _lock = threading.Lock()

    def __init__(self, args: list[str]):
        self._stderr = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=self._stderr,
                                     stdin=subprocess.DEVNULL, creationflags=no_window_flags(),
                                     bufsize=0)
        self.started = time.monotonic()
        with StreamProcess._lock:
            StreamProcess._active.append(self)
            excess = StreamProcess._active[:-MAX_STREAMS]
        for old in excess:
            old.stop()

    def read(self, size: int = 256 * 1024) -> bytes:
        try:
            return self.proc.stdout.read(size) or b""
        except (OSError, ValueError):
            return b""

    def stop(self) -> None:
        with StreamProcess._lock:
            if self in StreamProcess._active:
                StreamProcess._active.remove(self)
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass
        for stream in (self.proc.stdout, self._stderr):
            try:
                stream.close()
            except Exception:
                pass

    def error_text(self) -> str:
        try:
            self._stderr.seek(0)
            return self._stderr.read().decode("utf-8", "replace").strip()[-500:]
        except Exception:
            return ""


# ---------------------------------------------------------------------------
# Thumbnails and cover art
# ---------------------------------------------------------------------------

# Three at a time per drive, so that films on a drive that is stuck do not keep
# the pictures of every other drive waiting.
_thumb_locks: dict[str, threading.Semaphore] = {}
_thumb_locks_lock = threading.Lock()


def _thumb_lock(path: str) -> threading.Semaphore:
    with _thumb_locks_lock:
        return _thumb_locks.setdefault(drives.volume_of(path), threading.Semaphore(3))


def video_thumbnail(path: str, t: float, width: int = 320) -> bytes:
    """JPEG of the frame near *t* seconds (nearest keyframe: fast enough for hover previews)."""
    width = max(64, min(int(width), 1920))
    info = probe(path)
    if not info["video"]:
        raise MediaError("No video stream")
    key = hashlib.sha1(repr((_file_key(path), round(t, 1), width)).encode()).hexdigest()
    cached = _cache_dir("thumbs") / f"v_{key}.jpg"
    if cached.exists():
        return cached.read_bytes()
    vf = [f"scale={width}:-2"]
    if info["video"][0]["hdr"] and has_filter("zscale") and has_filter("tonemap"):
        vf.insert(0, _tonemap_chain())
    vf.append("format=yuvj420p")
    with _thumb_lock(path):
        r = _run([require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin",
                  "-skip_frame", "nokey", "-ss", f"{max(0.0, t):.3f}", "-i", path,
                  "-map", f"0:{info['video'][0]['index']}", "-frames:v", "1",
                  "-vf", ",".join(vf), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"],
                 timeout=30, binary=True)
    if r.returncode != 0 or not r.stdout:
        raise MediaError("Could not read a frame here")
    tmp = cached.with_suffix(".part")
    tmp.write_bytes(r.stdout)
    tmp.replace(cached)
    return r.stdout


_COVER_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")


def cover_art(path: str) -> Optional[tuple[bytes, str]]:
    """(image bytes, media type) from the file's embedded art or a cover image next to it."""
    info = probe(path)
    if info.get("cover") is not None:
        r = _run([require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin",
                  "-i", path, "-map", f"0:{info['cover']}", "-frames:v", "1",
                  "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "pipe:1"],
                 timeout=30, binary=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout, "image/jpeg"
    folder = os.path.dirname(path)
    try:
        names = {e.name.casefold(): e.path for e in os.scandir(folder) if e.is_file()}
    except OSError:
        names = {}
    for base in _COVER_NAMES:
        for ext, mtype in ((".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".png", "image/png"),
                           (".webp", "image/webp")):
            found = names.get(base + ext)
            if found:
                with open(found, "rb") as f:
                    return f.read(), mtype
    return None


def is_windows() -> bool:
    return IS_WINDOWS
