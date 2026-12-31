# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Converting a custom video for a camera source (use-your-own-video and change-video-source guides): scripts/convert_video.sh."""

import json
import shutil
import subprocess

import pytest

from lib import repo, va

SCRIPT = repo.VA / "scripts/convert_video.sh"
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def run(*args, cwd=None):
    return subprocess.run(["bash", str(SCRIPT), *map(str, args)], capture_output=True, text=True, cwd=cwd, timeout=300)


def probe(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=codec_name,profile,width,height,r_frame_rate,pix_fmt,nb_read_frames:format=format_name",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    data = json.loads(out.stdout)
    return {**data["streams"][0], "format": data["format"]["format_name"]}


def keyframes(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=flags", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return [i for i, line in enumerate(out.stdout.split()) if "K" in line]


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    path = tmp_path_factory.mktemp("clip") / "my clip.mp4"
    made = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=960x540:rate=25:duration=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv444p",
            "-c:a",
            "aac",
            "-y",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert made.returncode == 0, made.stderr
    return path


@pytest.fixture(scope="module")
def converted(source, tmp_path_factory):
    out = tmp_path_factory.mktemp("out") / "converted.avi"
    result = run(source, "-o", out, "-s", "640x360", "-r", "15", "-g", "30", "-n", "60", "-p", "ultrafast")
    assert result.returncode == 0, result.stdout + result.stderr
    return out


def test_the_result_is_h264_in_an_avi_without_audio(converted):
    info = probe(converted)
    assert info["codec_name"] == "h264" and "avi" in info["format"] and info["pix_fmt"] == "yuv420p"
    assert (
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(converted)],
            capture_output=True,
            text=True,
        ).stdout.strip()
        == ""
    )


def test_size_rate_and_frame_count_are_the_ones_asked_for(converted):
    info = probe(converted)
    assert (info["width"], info["height"]) == (640, 360)
    assert info["r_frame_rate"] == "15/1" and int(info["nb_read_frames"]) == 60


def test_a_keyframe_every_gop_and_the_loop_point_is_a_keyframe(converted):
    frames = keyframes(converted)
    assert frames == [0, 30], frames  # 60 frames, GOP 30: keyframes at 0 and 30, so the loop point (60 -> 0) is one


def test_the_default_output_name_is_next_to_the_input_and_never_the_input(source, tmp_path):
    copy = tmp_path / "clip.mp4"
    shutil.copy(source, copy)
    result = run(copy, "-p", "ultrafast", "-n", "30", "-g", "30")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "clip.avi").is_file() and copy.is_file()


def test_an_avi_input_gets_a_converted_name_instead_of_overwriting(converted, tmp_path):
    copy = tmp_path / "x.avi"
    shutil.copy(converted, copy)
    result = run(copy, "-p", "ultrafast")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "x_converted.avi").is_file()
    assert probe(copy)["nb_read_frames"] == "60"


def test_an_existing_output_is_kept_unless_force_is_given(source, converted):
    before = converted.stat().st_mtime_ns
    refused = run(source, "-o", converted, "-n", "30", "-g", "30", "-p", "ultrafast")
    assert refused.returncode != 0 and converted.stat().st_mtime_ns == before
    assert run(source, "-o", converted, "-n", "30", "-g", "30", "-p", "ultrafast", "-f").returncode == 0
    assert probe(converted)["nb_read_frames"] == "30"


def test_the_help_text_lists_the_options_and_exits_0():
    result = run("--help")
    assert result.returncode == 0
    for option in ("--output", "--bitrate", "--fps", "--size", "--gop", "--frames", "--force"):
        assert option in result.stdout


@pytest.mark.parametrize(
    "args,message",
    [
        ([], "No input"),
        (["/nonexistent.mp4"], "not found"),
        (["--fps", "0"], None),
        (["--bogus"], "Unknown option"),
    ],
)
def test_bad_invocations_fail_with_a_message_and_write_nothing(tmp_path, args, message):
    result = run(*args, cwd=tmp_path)
    assert result.returncode != 0 and list(tmp_path.iterdir()) == []
    if message:
        assert message in result.stdout + result.stderr


@pytest.mark.parametrize(
    "option,value",
    [
        ("--fps", "0"),
        ("--fps", "abc"),
        ("--fps", "-5"),
        ("--gop", "0"),
        ("--frames", "0"),
        ("--frames", "x"),
        ("--size", "big"),
        ("--size", "1920"),
        ("--bitrate", "fast"),
        ("--bitrate", "4MB"),
    ],
)
def test_a_wrong_value_is_refused_before_any_work(source, tmp_path, option, value):
    out = tmp_path / "o.avi"
    result = run(source, "-o", out, option, value)
    assert result.returncode != 0 and not out.exists(), result.stdout + result.stderr


@pytest.mark.parametrize("name", ["out.mp4", "out.mkv", "out", "out.AVI.txt"])
def test_the_output_must_be_an_avi(source, tmp_path, name):
    result = run(source, "-o", tmp_path / name)
    assert result.returncode != 0 and "must end in .avi" in result.stdout + result.stderr


def test_a_file_that_is_not_a_video_fails_cleanly(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_text("not a video")
    result = run(bad, "-o", tmp_path / "o.avi")
    assert result.returncode != 0 and "Traceback" not in result.stderr


def test_a_converted_file_name_is_one_the_cameras_file_accepts(converted):
    assert va.camera_config().parse_config({"cameras": [{"id": "a", "video": converted.name}]})
