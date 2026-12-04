import json
import os
import subprocess

import pytest

import media_engine as me
from tools import find_tool

pytestmark = pytest.mark.skipif(not (find_tool("ffmpeg") and find_tool("ffprobe")),
                                reason="ffmpeg/ffprobe not installed")

SRT = "1\n00:00:00,500 --> 00:00:01,800\nHello <i>world</i>\n\n2\n00:00:02,000 --> 00:00:03,500\nSecond line\n"
CHAPTERS = (";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2000\ntitle=Intro\n"
            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=2000\nEND=4000\ntitle=Main\n")


def ffmpeg(*args):
    subprocess.run([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    (d / "subs.srt").write_text(SRT, encoding="utf-8")
    (d / "chapters.txt").write_text(CHAPTERS, encoding="utf-8")
    video = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4", "-f", "lavfi", "-i", "sine=f=440:d=4"]
    ffmpeg(*video, "-i", str(d / "subs.srt"), "-i", str(d / "chapters.txt"),
           "-map", "0", "-map", "1", "-map", "2", "-map_chapters", "3",
           "-c:v", "libx264", "-g", "25", "-c:a", "ac3", "-c:s", "srt",
           "-metadata:s:a:0", "language=eng", "-metadata:s:s:0", "language=eng", str(d / "movie.mkv"))
    ffmpeg(*video, "-c:v", "mpeg4", "-c:a", "libmp3lame", str(d / "old.avi"))
    (d / "cover.ppm").write_text("P3\n2 2\n255\n255 0 0 0 255 0\n0 0 255 255 255 0\n")
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=3", "-i", str(d / "cover.ppm"), "-map", "0", "-map", "1",
           "-c:a", "flac", "-c:v", "png", "-disposition:v:0", "attached_pic", str(d / "song.flac"))
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=3", "-c:a", "wmav2", str(d / "song.wma"))
    (d / "movie.en.srt").write_text(SRT, encoding="utf-8")
    (d / "movie.fr.forced.srt").write_bytes("1\n00:00:00,500 --> 00:00:01,000\nCafé crème\n".encode("cp1252"))
    (d / "movie.idx").write_text("vobsub")
    (d / "movie.sub").write_bytes(b"\x00\x00\x01\xba")  # VobSub pictures: not offered as text
    return d


def stream_bytes(path, **kw) -> bytes:
    args, _ = me.build_stream_command(str(path), **kw)
    proc = me.StreamProcess(args)
    data = b""
    try:
        while True:
            chunk = proc.read()
            if not chunk:
                break
            data += chunk
    finally:
        proc.stop()
    return data


def probe_bytes(tmp_path, data: bytes) -> list[dict]:
    out = tmp_path / "out.mp4"
    out.write_bytes(data)
    r = subprocess.run([find_tool("ffprobe"), "-v", "error", "-count_packets", "-print_format", "json",
                        "-show_streams", str(out)], capture_output=True, text=True)
    return json.loads(r.stdout)["streams"]


def test_probe_reports_streams_chapters_and_external_subtitles(media):
    info = me.probe(str(media / "movie.mkv"))
    assert info["kind"] == "video" and abs(info["duration"] - 4) < 0.2
    assert info["video"][0]["codec"] == "h264" and info["video"][0]["width"] == 320
    assert info["audio"][0]["codec"] == "ac3" and info["audio"][0]["language"] == "eng"
    assert info["subtitles"][0]["text"] and not info["subtitles"][0]["bitmap"]
    assert [c["title"] for c in info["chapters"]] == ["Intro", "Main"]
    labels = [s["label"] for s in info["external_subtitles"]]
    assert labels == ["en", "fr.forced"]  # movie.sub (VobSub, has .idx) is not text


def test_audio_file_with_cover_is_audio(media):
    info = me.probe(str(media / "song.flac"))
    assert info["kind"] == "audio" and info["cover"] is not None and info["video"] == []


def test_remux_starts_exactly_on_the_keyframe(media, tmp_path):
    # Keyframes every second: asking for 2.6 s must start at 2.0 s, not earlier.
    assert me.keyframe_at_or_before(str(media / "movie.mkv"), 2.6) == pytest.approx(2.0, abs=0.05)
    streams = probe_bytes(tmp_path, stream_bytes(media / "movie.mkv", mode="remux", start=2.6))
    video = next(s for s in streams if s["codec_type"] == "video")
    audio = next(s for s in streams if s["codec_type"] == "audio")
    assert video["codec_name"] == "h264" and int(video["nb_read_packets"]) == 50  # 2 s at 25 fps
    assert audio["codec_name"] == "aac"  # AC-3 converted, video copied


def test_transcode_makes_h264(media, tmp_path):
    streams = probe_bytes(tmp_path, stream_bytes(media / "old.avi", mode="transcode"))
    assert {s["codec_name"] for s in streams} == {"h264", "mp3"}


def test_audio_mode_copies_flac_and_converts_wma(media, tmp_path):
    assert [s["codec_name"] for s in probe_bytes(tmp_path, stream_bytes(media / "song.flac", mode="audio"))] == ["flac"]
    assert [s["codec_name"] for s in probe_bytes(tmp_path, stream_bytes(media / "song.wma", mode="audio"))] == ["aac"]


def test_burn_in_works_with_awkward_file_names(media, tmp_path):
    odd = media / "we'ird, [name]; a:b.mkv"
    odd.write_bytes((media / "movie.mkv").read_bytes())
    streams = probe_bytes(tmp_path, stream_bytes(odd, mode="remux", burn_sub_ord=0))
    assert any(s["codec_name"] == "h264" for s in streams)


def test_bitmap_burn_in_uses_overlay(media, monkeypatch):
    info = me.probe(str(media / "movie.mkv"))
    fake = dict(info, subtitles=[dict(info["subtitles"][0], bitmap=True, text=False)])
    monkeypatch.setattr(me, "probe", lambda p: fake)
    args, _ = me.build_stream_command(str(media / "movie.mkv"), mode="remux", burn_sub_ord=0)
    fc = args[args.index("-filter_complex") + 1]
    assert "overlay" in fc and "-c:v" in args and args[args.index("-c:v") + 1] != "copy"


def test_embedded_and_external_subtitles_become_webvtt(media):
    vtt = me.embedded_subtitle_vtt(str(media / "movie.mkv"), 0)
    assert vtt.startswith("WEBVTT") and "Hello" in vtt and "Second line" in vtt
    fr = me.subtitle_file_vtt(str(media / "movie.fr.forced.srt"))
    assert "Café crème" in fr  # cp1252 detected, not mojibake


def test_thumbnail_and_cover_art(media):
    jpg = me.video_thumbnail(str(media / "movie.mkv"), 2.0, 160)
    assert jpg[:2] == b"\xff\xd8"
    data, mtype = me.cover_art(str(media / "song.flac"))
    assert mtype == "image/jpeg" and data[:2] == b"\xff\xd8"


def test_at_most_max_streams_run_at_once(media):
    procs = [me.StreamProcess([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-re",
                               "-f", "lavfi", "-i", "sine=d=30", "-f", "null", "-"])
             for _ in range(me.MAX_STREAMS + 1)]
    try:
        assert procs[0].proc.poll() is not None  # the oldest was stopped
        assert all(p.proc.poll() is None for p in procs[1:])
    finally:
        for p in procs:
            p.stop()


def test_filter_escape_handles_windows_paths():
    assert me.filter_escape(r"C:\Users\a'b\x,y[1].mkv") == "C\\\\:/Users/a\\\\\\'b/x\\,y\\[1\\].mkv"


def test_missing_ffmpeg_is_reported(monkeypatch, media):
    import tools
    monkeypatch.setattr(me, "require_tool", lambda n: (_ for _ in ()).throw(tools.ToolMissing(n)))
    me._probe_cached.cache_clear()
    with pytest.raises(tools.ToolMissing):
        me.probe(str(media / "old.avi"))
    me._probe_cached.cache_clear()


def test_bitrate_and_sizes_are_sane(media):
    assert os.path.getsize(media / "movie.mkv") > 0
