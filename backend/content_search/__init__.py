"""
"Find by what's inside": private, on-device search of files by their contents
and meaning.

Pieces (each small and testable on its own):

* ``rules``        what may be indexed (never system folders or secret files)
* ``extractors``   text out of TXT/CSV/code, PDF, DOCX/XLSX/PPTX, HTML, EML, RTF
* ``ocr``          Windows' built-in OCR for photos and scanned PDFs (optional)
* ``chunking``     split text into ~300-500 token passages
* ``store``        SQLite: file list, FTS5 keyword index, vectors
* ``embedder``     the meaning model (ONNX Runtime) or a deterministic stub
* ``query_parser`` "pdf from last year in Downloads" -> filters + words
* ``ranking``      hybrid ranking (reciprocal-rank fusion + small boosts)
* ``indexer``      background job: walk, extract, chunk, embed; pause/resume
* ``search``       runs a query end to end
* ``api``          the /search/* routes

This feature only ever *reads* user files. Nothing here writes, moves or
deletes anything outside the app's own index database.
"""
