"""Where one /explorer/list request spends its time, step by step.

    python profile_request.py <backend folder> <folder to list> [more folders]

Runs the real server in this process and wraps each step with a clock."""
import cProfile
import http.client
import io
import json
import os
import pstats
import sys
import tempfile
import threading
import time
from urllib.parse import quote

sys.path.insert(0, sys.argv[1])
os.environ.setdefault("APP_DATA_DIR", tempfile.mkdtemp())
os.environ["WSS_API_TOKEN"] = "timing"
import fastapi.routing as routing  # noqa: E402
import starlette.responses as responses  # noqa: E402
import uvicorn  # noqa: E402
import file_explorer as fe  # noqa: E402
import main  # noqa: E402

spent: dict = {}


def clock(owner, name, label):
    real = getattr(owner, name, None)
    if real is None:
        spent[f"(no {label})"] = 0
        return

    def wrapped(*a, **k):
        t = time.perf_counter()
        try:
            return real(*a, **k)
        finally:
            spent[label] = spent.get(label, 0) + time.perf_counter() - t
    setattr(owner, name, wrapped)


clock(fe, "list_directory", "read and sort the folder")
clock(routing, "jsonable_encoder", "FastAPI converts every value")
clock(responses.JSONResponse, "render", "write the JSON text")

server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=8799, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.05)


def request(folder):
    c = http.client.HTTPConnection("127.0.0.1", 8799)
    t = time.perf_counter()
    c.request("GET", "/explorer/list?path=" + quote(folder), headers={"X-WSS-Token": "timing"})
    r = c.getresponse()
    first = time.perf_counter() - t
    body = r.read()
    return r.status, first, time.perf_counter() - t, body


for folder in sys.argv[2:]:
    for i in range(5):
        spent.clear()
        status, first, total, body = request(folder)
        n = len(json.loads(body)["entries"])
        print(json.dumps({"entries": n, "round": i, "status": status, "totalMs": round(total * 1000),
                          "firstByteMs": round(first * 1000), "MB": round(len(body) / 1e6, 1),
                          **{k: round(v * 1000) for k, v in spent.items()}}), flush=True)

# One more, with a full profile of the server's own thread.
prof = cProfile.Profile()
app = main.app


async def profiled(scope, receive, send):
    prof.enable()
    try:
        await app(scope, receive, send)
    finally:
        prof.disable()


server.config.loaded_app = profiled
c = http.client.HTTPConnection("127.0.0.1", 8798)
s2 = uvicorn.Server(uvicorn.Config(profiled, host="127.0.0.1", port=8798, log_level="error", lifespan="off"))
threading.Thread(target=s2.run, daemon=True).start()
while not s2.started:
    time.sleep(0.05)
c.request("GET", "/explorer/list?path=" + quote(sys.argv[2]), headers={"X-WSS-Token": "timing"})
c.getresponse().read()
out = io.StringIO()
pstats.Stats(prof, stream=out).sort_stats("cumulative").print_stats(22)
print(out.getvalue())
os._exit(0)
