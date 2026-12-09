"""
Indexing benchmark: generates N files (text, Markdown, CSV, DOCX, PDF) in a
temporary folder, indexes them and reports time and index size, then times a
few searches.

    cd backend
    python -m content_search.bench --files 5000            # stub embedder (no model)
    python -m content_search.bench --files 2000 --real     # the bundled model

Nothing outside the temporary folder is read or written.
"""

from __future__ import annotations

import argparse
import os
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORDS = ("rent agreement landlord tenant invoice salary payslip insurance policy premium tax "
         "receipt bank statement electricity bill water passport visa ticket train flight hotel "
         "booking school fees marks certificate medical prescription doctor hospital loan emi "
         "warranty phone laptop router password project report meeting minutes budget plan "
         "किराया समझौता मकान मालिक बिजली बिल वेतन വാടക കരാർ നികുതി രസീത് ശമ്പളം").split()


def _sentence(rng: random.Random, n: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(n)).capitalize() + "."


def generate(folder: Path, count: int, seed: int = 7) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
    from content_fixtures import make_docx, make_pdf  # noqa: E402

    rng = random.Random(seed)
    for i in range(count):
        sub = folder / f"set{i % 40:02d}"
        sub.mkdir(parents=True, exist_ok=True)
        kind = i % 10
        paras = [_sentence(rng, rng.randint(8, 30)) for _ in range(rng.randint(3, 40))]
        if kind < 5:
            (sub / f"note{i}.txt").write_text("\n\n".join(paras), encoding="utf-8")
        elif kind == 5:
            (sub / f"readme{i}.md").write_text("# Title\n\n" + "\n\n".join(paras), encoding="utf-8")
        elif kind == 6:
            rows = "\n".join(f"{rng.choice(WORDS)},{rng.randint(1, 99999)}" for _ in range(50))
            (sub / f"table{i}.csv").write_text("item,amount\n" + rows, encoding="utf-8")
        elif kind in (7, 8):
            make_docx(sub / f"letter{i}.docx", paras)
        else:
            ascii_paras = [p.encode("ascii", "ignore").decode() or "blank" for p in paras]
            make_pdf(sub / f"scan{i}.pdf", [" ".join(ascii_paras[j:j + 3]) for j in range(0, len(ascii_paras), 3)])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=int, default=5000)
    ap.add_argument("--real", action="store_true", help="use the bundled meaning model")
    ap.add_argument("--keep", action="store_true", help="keep the generated folder")
    args = ap.parse_args()

    if not args.real:
        os.environ["WSS_EMBEDDER"] = "stub"
    tmp = Path(tempfile.mkdtemp(prefix="wss-bench-"))
    # Point the "user profile" at the temp dir so the safety rules accept it.
    os.environ.update(USERPROFILE=str(tmp), APP_DATA_DIR=str(tmp / "appdata"))
    docs = tmp / "Documents"
    try:
        t0 = time.perf_counter()
        generate(docs, args.files)
        gen = time.perf_counter() - t0
        raw = sum(p.stat().st_size for p in docs.rglob("*") if p.is_file())

        from content_search import embedder
        from content_search.indexer import SearchService
        from content_search.search import run_query

        svc = SearchService(tmp / "index" / "content_index.db")
        svc.update_settings({"throttle_ms": 0, "pause_on_battery_saver": False})
        svc.set_folders([str(docs)])
        t0 = time.perf_counter()
        svc.start()
        svc.wait()
        took = time.perf_counter() - t0
        st = svc.status()

        t1 = time.perf_counter()
        svc.start()
        svc.wait()
        rerun = time.perf_counter() - t1

        latencies = []
        for q in ("rent agreement landlord", "payslip last year", "pdf with tax receipt", "വാടക കരാർ",
                  "medical prescription", "big files"):
            t = time.perf_counter()
            run_query(svc, q)
            latencies.append((time.perf_counter() - t) * 1000)

        stats = st["stats"]
        print(f"embedder:        {embedder.embedder_status()['model'] or 'none'}")
        print(f"files:           {args.files}  ({raw / 1e6:.1f} MB of documents, generated in {gen:.1f}s)")
        print(f"first index:     {took:.1f}s  ({args.files / took:.0f} files/s)")
        print(f"re-index (no changes): {rerun:.2f}s")
        print(f"passages:        {stats['passages']}  vectors: {stats['vectors']}")
        print(f"index size:      {stats['index_bytes'] / 1e6:.1f} MB")
        print(f"query latency:   median {sorted(latencies)[len(latencies) // 2]:.0f} ms, max {max(latencies):.0f} ms")
        svc.store.close_all()
    finally:
        if args.keep:
            print("kept", tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
