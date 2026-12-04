"""
Image engine for the built-in viewer.

The UI shows JPEG/PNG/GIF/WebP/AVIF/BMP/ICO/SVG directly. Everything else
(HEIC/HEIF from phones, TIFF incl. multi-page, PSD, TGA, DDS, JPEG 2000,
camera RAW, ...) is decoded here and sent as PNG (if it has transparency) or
high-quality JPEG. EXIF orientation is applied. Results are cached on disk.
"""

from __future__ import annotations

import hashlib
import io
import os
from fractions import Fraction
from pathlib import Path
from typing import Optional

from file_kinds import NATIVE_IMAGE_EXTS, RAW_IMAGE_EXTS
from safety import app_data_dir

try:
    from PIL import ExifTags, Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 400_000_000  # big panoramas are fine; refuse absurd sizes
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HAS_HEIF = True
except Exception:  # pragma: no cover
    HAS_HEIF = False

try:
    import rawpy
    HAS_RAW = True
except Exception:  # pragma: no cover
    HAS_RAW = False


class ImageError(RuntimeError):
    pass


def _cache_dir() -> Path:
    d = Path(app_data_dir()) / "cache" / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(path: str, *extra) -> str:
    st = os.stat(path)
    return hashlib.sha1(repr((os.path.abspath(path), st.st_size, int(st.st_mtime), extra)).encode()).hexdigest()


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def is_native(path: str) -> bool:
    return _ext(path) in NATIVE_IMAGE_EXTS


def _open_raw(path: str, max_side: Optional[int]) -> "Image.Image":
    if not HAS_RAW:
        raise ImageError("Camera RAW support is not installed")
    with rawpy.imread(path) as raw:
        # The embedded JPEG preview is what the camera showed; it is instant
        # and full size on most cameras. Fall back to developing the RAW.
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                img = Image.open(io.BytesIO(thumb.data))
                img.load()
                if max(img.size) >= min(max_side or 1600, 1600):
                    return ImageOps.exif_transpose(img)
        except Exception:
            pass
        rgb = raw.postprocess(use_camera_wb=True, half_size=bool(max_side and max_side <= 2000),
                              no_auto_bright=False, output_bps=8)
    return Image.fromarray(rgb)


def open_image(path: str, page: int = 0, max_side: Optional[int] = None) -> "Image.Image":
    if not HAS_PIL:
        raise ImageError("Image support is not installed")
    ext = _ext(path)
    try:
        if ext in RAW_IMAGE_EXTS:
            img = _open_raw(path, max_side)
        else:
            img = Image.open(path)
            if page:
                img.seek(min(page, getattr(img, "n_frames", 1) - 1))
            img.load()
            img = ImageOps.exif_transpose(img)
    except ImageError:
        raise
    except Exception as exc:
        raise ImageError(f"This image could not be opened ({exc.__class__.__name__}: {exc})") from exc
    if img.mode in ("I;16", "I;16B", "I;16L", "I"):
        img = img.point(lambda v: v * (1 / 256)).convert("L")
    elif img.mode == "F":
        img = img.convert("L")
    elif img.mode in ("CMYK", "YCbCr", "LAB", "HSV", "P", "PA", "1", "LA", "RGBa", "La"):
        img = img.convert("RGBA" if ("A" in img.mode or "transparency" in img.info) else "RGB")
    if max_side and max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def _has_alpha(img: "Image.Image") -> bool:
    if img.mode not in ("RGBA", "LA"):
        return False
    extrema = img.getchannel("A").getextrema()
    return extrema[0] < 255


def render(path: str, page: int = 0, max_side: Optional[int] = None) -> tuple[bytes, str]:
    """Bytes + media type of *path* in a format the UI can show."""
    key = _key(path, "render", page, max_side)
    for ext, mtype in ((".jpg", "image/jpeg"), (".png", "image/png")):
        cached = _cache_dir() / f"{key}{ext}"
        if cached.exists():
            return cached.read_bytes(), mtype
    img = open_image(path, page=page, max_side=max_side)
    buf = io.BytesIO()
    if _has_alpha(img):
        img.save(buf, "PNG", optimize=False, compress_level=3)
        ext, mtype = ".png", "image/png"
    else:
        icc = img.info.get("icc_profile")
        img.convert("RGB").save(buf, "JPEG", quality=93, subsampling=0, icc_profile=icc)
        ext, mtype = ".jpg", "image/jpeg"
    data = buf.getvalue()
    tmp = _cache_dir() / f"{key}{ext}.part"
    tmp.write_bytes(data)
    tmp.replace(_cache_dir() / f"{key}{ext}")
    return data, mtype


def thumbnail(path: str, size: int = 256) -> bytes:
    size = max(32, min(int(size), 1024))
    key = _key(path, "thumb", size)
    cached = _cache_dir() / f"{key}.thumb.jpg"
    if cached.exists():
        return cached.read_bytes()
    if _ext(path) == ".svg":
        raise ImageError("SVG thumbnails are drawn by the UI")
    img = open_image(path, max_side=size * 2 if _ext(path) in RAW_IMAGE_EXTS else None)
    img.thumbnail((size, size), Image.LANCZOS)
    if img.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", img.size, (32, 32, 36))
        bg.paste(img, mask=img.getchannel("A"))
        img = bg
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=82)
    data = buf.getvalue()
    tmp = cached.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(cached)
    return data


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

def _num(v) -> Optional[float]:
    try:
        if isinstance(v, tuple) and len(v) == 2:
            return float(Fraction(int(v[0]), int(v[1]))) if v[1] else None
        return float(v)
    except Exception:
        return None


def _gps(gps: dict) -> Optional[dict]:
    try:
        def deg(values, ref):
            d, m, s = (_num(x) for x in values)
            val = d + m / 60 + s / 3600
            return -val if ref in ("S", "W") else val
        return {"lat": round(deg(gps[2], gps[1]), 6), "lon": round(deg(gps[4], gps[3]), 6)}
    except Exception:
        return None


def metadata(path: str) -> dict:
    st = os.stat(path)
    meta: dict = {"name": os.path.basename(path), "size": st.st_size, "modified": st.st_mtime,
                  "native": is_native(path), "format": _ext(path).lstrip(".").upper()}
    if not HAS_PIL or _ext(path) == ".svg":
        return meta
    try:
        if _ext(path) in RAW_IMAGE_EXTS and HAS_RAW:
            with rawpy.imread(path) as raw:
                s = raw.sizes
                meta.update({"width": s.width, "height": s.height, "raw": True})
            img = None
        else:
            img = Image.open(path)
            meta.update({"width": img.width, "height": img.height, "mode": img.mode,
                         "format": img.format or meta["format"],
                         "frames": getattr(img, "n_frames", 1),
                         "animated": bool(getattr(img, "is_animated", False)),
                         "icc_profile": bool(img.info.get("icc_profile"))})
    except Exception as exc:
        meta["error"] = str(exc)
        return meta

    exif = {}
    try:
        raw_exif = img.getexif() if img is not None else None
        if raw_exif:
            merged = dict(raw_exif)
            try:
                merged.update(raw_exif.get_ifd(ExifTags.IFD.Exif))
            except Exception:
                pass
            names = {v: k for k, v in ExifTags.TAGS.items()}
            def tag(name):
                return merged.get(names.get(name))
            exif = {
                "camera": " ".join(str(x).strip("\x00 ") for x in (tag("Make"), tag("Model")) if x).strip() or None,
                "lens": (str(tag("LensModel")).strip("\x00 ") if tag("LensModel") else None),
                "taken": str(tag("DateTimeOriginal") or tag("DateTime") or "").strip("\x00 ") or None,
                "exposure": _num(tag("ExposureTime")),
                "aperture": _num(tag("FNumber")),
                "iso": _num(tag("ISOSpeedRatings") or tag("PhotographicSensitivity")),
                "focal_length": _num(tag("FocalLength")),
                "flash": tag("Flash"),
                "software": str(tag("Software")).strip("\x00 ") if tag("Software") else None,
                "orientation": tag("Orientation"),
            }
            try:
                gps = raw_exif.get_ifd(ExifTags.IFD.GPSInfo)
                if gps:
                    exif["gps"] = _gps(gps)
            except Exception:
                pass
    except Exception:
        pass
    meta["exif"] = {k: v for k, v in exif.items() if v not in (None, "")}
    return meta
