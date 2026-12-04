"""
Which built-in viewer opens which file type.

Kept in one place so the backend, the folder playlist and the UI agree.
"""

from __future__ import annotations

import os
import re

VIDEO_EXTS = frozenset("""
.mp4 .m4v .mkv .webm .avi .mov .qt .wmv .asf .flv .f4v .mpg .mpeg .mpe .m1v .m2v .vob
.ts .m2ts .mts .tp .trp .3gp .3g2 .ogv .rm .rmvb .divx .xvid .mxf .dv .y4m .hevc .h264
.h265 .264 .265 .av1 .ivf .nut .mjpeg .mjpg .amv .dvr-ms .wtv .evo
""".split())

AUDIO_EXTS = frozenset("""
.mp3 .m4a .m4b .aac .flac .wav .wave .ogg .oga .opus .wma .ape .alac .aif .aiff .aifc
.ac3 .eac3 .dts .dtshd .thd .mka .wv .tta .mpc .mp2 .mpa .amr .au .snd .caf .spx .dsf
.dff .gsm .ra .mid .midi .mod .xm .it .s3m .voc .w64 .rf64
""".split())

# Rendered by the browser engine as-is.
NATIVE_IMAGE_EXTS = frozenset(".jpg .jpeg .jpe .jfif .pjpeg .pjp .png .apng .gif .webp .avif .bmp .dib .ico .cur .svg".split())
# Converted by the backend first.
CONVERTED_IMAGE_EXTS = frozenset("""
.heic .heif .hif .tif .tiff .psd .tga .icb .vda .vst .dds .pcx .ppm .pgm .pbm .pnm .pfm
.qoi .jp2 .j2k .jpf .jpx .jpm .icns .sgi .rgb .rgba .bw .ras .sun .xbm .blp .ftc .ftu
.dcx .fit .fits .im .msp .wmf .emf .exr .hdr
.dng .cr2 .cr3 .crw .nef .nrw .arw .srf .sr2 .orf .rw2 .raf .pef .srw .x3f .3fr .erf
.kdc .dcr .mrw .mos .mef .iiq .rwl .gpr
""".split())
RAW_IMAGE_EXTS = frozenset("""
.dng .cr2 .cr3 .crw .nef .nrw .arw .srf .sr2 .orf .rw2 .raf .pef .srw .x3f .3fr .erf
.kdc .dcr .mrw .mos .mef .iiq .rwl .gpr
""".split())
IMAGE_EXTS = NATIVE_IMAGE_EXTS | CONVERTED_IMAGE_EXTS

PDF_EXTS = frozenset({".pdf"})

ARCHIVE_EXTS = frozenset("""
.zip .zipx .7z .rar .r00 .001 .tar .gz .tgz .gzip .bz2 .bzip2 .tbz .tbz2 .xz .txz .lzma
.zst .tzst .z .taz .cab .iso .img .wim .swm .esd .dmg .vhd .vhdx .vmdk .vdi .qcow2
.lzh .lha .arj .cpio .rpm .deb .xar .pkg .squashfs .udf .msi .chm .apk .jar .war .ear
.xpi .cbz .cbr .cb7 .cbt
""".split())

TEXT_EXTS = frozenset("""
.txt .text .log .md .markdown .rst .csv .tsv .json .jsonc .json5 .ndjson .xml .yaml .yml
.toml .ini .cfg .conf .config .properties .env .gitignore .gitattributes .editorconfig
.html .htm .xhtml .css .scss .sass .less .js .mjs .cjs .jsx .ts .tsx .vue .svelte
.py .pyw .pyi .rb .php .java .kt .kts .scala .groovy .gradle .go .rs .c .h .cc .cpp .cxx
.hpp .hh .hxx .cs .fs .vb .swift .m .mm .dart .lua .pl .pm .r .jl .sql .sh .bash .zsh
.fish .ps1 .psm1 .psd1 .bat .cmd .vbs .reg .inf .nfo .diz .srt .vtt .ass .ssa .sub
.tex .bib .dockerfile .makefile .cmake .mk .proto .graphql .gql .tf .hcl .nix .zig
.asm .s .clj .cljs .ex .exs .erl .hrl .hs .elm .ml .mli .f90 .pas .ada .v .sv .vhd
.patch .diff .lock .csproj .vcxproj .sln .props .targets .plist .manifest
""".split()) - {".vhd"}  # .vhd is a disk image far more often than VHDL

# Plain-text files that are usually named without an extension.
TEXT_NAMES = frozenset({"readme", "license", "licence", "copying", "authors", "changelog",
                        "makefile", "dockerfile", "notice", "todo", "contributing"})


def kind_of(path: str) -> str:
    """'video' | 'audio' | 'image' | 'pdf' | 'archive' | 'text' | 'other'."""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    if ext == ".ts":
        # MPEG transport stream or TypeScript source: tell them apart by size
        # (a 188-byte sync pattern would be more exact, but size is enough).
        try:
            return "video" if os.path.getsize(path) > 2 * 1024 * 1024 else "text"
        except OSError:
            return "text"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in ARCHIVE_EXTS or re.search(r"\.(part\d+\.rar|7z\.\d{3}|zip\.\d{3}|r\d\d)$", name):
        return "archive"
    if ext in TEXT_EXTS or (not ext and name in TEXT_NAMES):
        return "text"
    return "other"


_NATURAL = re.compile(r"(\d+)")


def natural_key(name: str):
    """Sort 'Episode 2' before 'Episode 10'."""
    return [int(part) if part.isdigit() else part.casefold() for part in _NATURAL.split(name)]


MEDIA_TYPES = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".ogv": "video/ogg", ".ogg": "audio/ogg", ".oga": "audio/ogg",
    ".opus": "audio/ogg", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4",
    ".aac": "audio/aac", ".flac": "audio/flac", ".wav": "audio/wav", ".wave": "audio/wav",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".jpe": "image/jpeg", ".jfif": "image/jpeg",
    ".pjpeg": "image/jpeg", ".pjp": "image/jpeg", ".png": "image/png", ".apng": "image/apng",
    ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif", ".bmp": "image/bmp",
    ".dib": "image/bmp", ".ico": "image/x-icon", ".cur": "image/x-icon",
    ".svg": "image/svg+xml", ".pdf": "application/pdf",
}


def media_type(path: str) -> str:
    return MEDIA_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
