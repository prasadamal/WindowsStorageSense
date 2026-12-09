import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import main
from helpers import AUTH
from tools import tool_status


@pytest.fixture
def viewer(db, fake_windows):
    with TestClient(main.app, base_url="http://127.0.0.1:8765") as client:
        yield client


def test_file_range_and_encoding(viewer, tmp_path):
    path = tmp_path / "trip & diary.txt"
    path.write_bytes("Kerala ☀".encode("utf-16"))
    info = viewer.get("/view/info", headers=AUTH, params={"p": str(path)}).json()
    assert info["kind"] == "text"
    response = viewer.get("/view/file?" + info["signed"], headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.content == path.read_bytes()[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{path.stat().st_size}"
    assert viewer.get("/view/text", headers=AUTH, params={"p": str(path)}).json()["text"] == "Kerala ☀"


def test_image_pages(viewer, tmp_path):
    path = tmp_path / "pages.tiff"
    first = Image.new("RGB", (8, 8), "red")
    second = Image.new("RGB", (8, 8), "blue")
    first.save(path, save_all=True, append_images=[second])
    meta = viewer.get("/view/image/meta", headers=AUTH, params={"p": str(path)}).json()
    assert meta["frames"] == 2
    response = viewer.get("/view/image", headers=AUTH, params={"p": str(path), "page": 1})
    assert response.status_code == 200
    with Image.open(io.BytesIO(response.content)) as im:
        r, g, b = im.convert("RGB").getpixel((1, 1))
        assert b > 225 and r < 30 and g < 30


def test_archive_listing(viewer, tmp_path):
    if not tool_status()["7z"]:
        pytest.skip("7-Zip is not installed; Windows CI bundles it")
    path = tmp_path / "photos.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("shots/photo.txt", "frame")
    response = viewer.post("/archive/list", headers=AUTH, json={"path": str(path)})
    assert response.status_code == 200
    entries = {entry["path"]: entry for entry in response.json()["entries"]}
    assert entries["shots"]["dir"]
    assert entries["shots/photo.txt"]["size"] == 5
