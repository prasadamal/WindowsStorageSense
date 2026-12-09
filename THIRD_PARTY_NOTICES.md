# Third-party software shipped with this app

The Windows installer bundles the programs below, unmodified, in the
`resources/tools` folder (FFmpeg, 7-Zip) and `resources/models` folder (the
search model). The app runs them as separate programs. Exact
versions and download hashes are pinned in `scripts/fetch-tools.py`.

## FFmpeg 9.1 (ffmpeg.exe, ffprobe.exe)

- Used for: video/audio playback of formats the built-in browser engine
  cannot decode (MKV, AVI, WMV, HEVC, AC-3/DTS audio, ...), subtitles,
  thumbnails.
- Build: "essentials" static build by gyan.dev,
  https://github.com/GyanD/codexffmpeg/releases/tag/9.1
- License: **GNU GPL version 3** (the build includes GPL components such as
  x264 and x265). Full text: `FFMPEG-LICENSE.txt`; build configuration and
  the exact FFmpeg source commit: `FFMPEG-README.txt`.
- Source code: https://ffmpeg.org/download.html and
  https://github.com/FFmpeg/FFmpeg (commit listed in `FFMPEG-README.txt`).
  On request we will provide the complete corresponding source for three
  years from the date of each release, as the GPL requires.

## 7-Zip 26.06 (7z.exe, 7z.dll)

- Used for: opening, extracting, testing and creating archives
  (7z, ZIP, RAR, TAR, GZ, BZ2, XZ, ZST, ISO, CAB, WIM, DMG, and more).
- Copyright (C) Igor Pavlov. https://www.7-zip.org/
- License: GNU LGPL 2.1 or later, with the **unRAR license restriction**: the
  unRAR code may be used to decompress RAR archives but not to re-create the
  RAR compression algorithm. Some parts are under the BSD 3-clause license.
  Full text: `7ZIP-LICENSE.txt`.
- Source code: https://www.7-zip.org/download.html and
  https://github.com/ip7z/7zip

## multilingual-e5-small (search "meaning" model)

- Used for: "Find by what's inside" meaning search. Runs on this PC only.
- Files: `resources/models/multilingual-e5-small/model_quantized.onnx` and
  `tokenizer.json` (8-bit quantized ONNX export).
- Authors: Liang Wang, Nan Yang, Xiaolong Huang, Linjun Yang, Rangan
  Majumder, Furu Wei (Microsoft), "Multilingual E5 Text Embeddings: A
  Technical Report", 2024. https://huggingface.co/intfloat/multilingual-e5-small
- ONNX conversion: https://huggingface.co/Xenova/multilingual-e5-small
  (pinned commit and SHA-256 in `scripts/fetch-tools.py`).
- License: **MIT**. The tokenizer comes from XLM-RoBERTa (MIT).

## Python packages bundled in the backend

Pillow (MIT-CMU), pillow-heif (BSD-3-Clause; bundles libheif, LGPL-3.0),
rawpy (MIT; bundles LibRaw, LGPL-2.1 / CDDL), FastAPI / Starlette (BSD-3),
uvicorn (BSD-3), pydantic (MIT), psutil (BSD-3), Send2Trash (BSD-3),
APScheduler (MIT), charset-normalizer (MIT).

For content search: ONNX Runtime (MIT, Microsoft), tokenizers (Apache-2.0,
Hugging Face), pypdfium2 (Apache-2.0 or BSD-3-Clause; bundles PDFium,
BSD-3-Clause with Apache-2.0 and other permissive parts), NumPy
(BSD-3-Clause), and on Windows PyWinRT `winrt-*` packages (MIT), which call
Windows' built-in OCR engine (part of Windows, not shipped by us).

## JavaScript packages bundled in the UI

React (MIT), pdf.js / pdfjs-dist (Apache-2.0), highlight.js (BSD-3-Clause),
marked (MIT), DOMPurify (Apache-2.0 or MPL-2.0), Recharts (MIT),
lucide-react (ISC), axios (MIT), zustand (MIT), Electron (MIT; includes
Chromium, BSD-style and others).
