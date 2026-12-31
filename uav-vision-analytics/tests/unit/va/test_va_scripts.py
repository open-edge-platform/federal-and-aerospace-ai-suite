# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The helper scripts the guides ask users to run."""

import json
import os
import re
import shutil
import subprocess

import pytest

from lib import repo

SCRIPTS = repo.VA / "scripts"
CONVERT = str(SCRIPTS / "convert_video.sh")
GIDS = str(SCRIPTS / "update_device_gids.sh")
BENCH = repo.VA / "benchmark" / "calc_stream_density.sh"
GID_KEYS = ("GPU_RENDER_GID", "GPU_CARD_GID", "NPU_GID", "CAMERA_GID")  # in the order the script assigns them
PLACEHOLDERS = [str(65501 + i) for i in range(4)]  # unused group numbers for devices without a group of their own, in that order
ROOT_OWNED_DEVICES = {"GPU_DEVICE": "/dev/null", "GPU_RENDER_DEVICE": "/dev/null", "NPU_DEVICE": "/dev/null", "CAMERA_DEVICE_1": "/dev/null"}


def sh(*cmd, env=None):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env={**os.environ, **(env or {})}, timeout=120)


# ── convert_video.sh (use-your-own-video.md) ──────────────────────────────────


def test_convert_help_lists_every_option_the_guide_uses():
    result = sh(CONVERT, "--help")
    assert result.returncode == 0
    for option in ("--output", "--bitrate", "--fps", "--size", "--gop", "--frames", "--preset", "--no-trim", "--force"):
        assert option in result.stdout, option


@pytest.mark.parametrize(
    "args,message",
    [
        ((), "No input file given"),
        (("/nonexistent.mp4",), "Input file not found"),
        (("x.mp4", "--bogus"), "Unknown option: --bogus"),
        (("a.mp4", "b.mp4"), "Unexpected argument: b.mp4"),
        (("{input}", "--fps", "0"), "--fps must be a positive integer"),
        (("{input}", "--gop", "x"), "--gop must be a positive integer"),
        (("{input}", "--frames", "-1"), "--frames must be a positive integer"),
        (("{input}", "--size", "640"), "--size must look like 1920x1080"),
        (("{input}", "--bitrate", "fast"), "--bitrate must look like 4M or 4000k"),
        (("{input}", "-o", "{dir}/out.mp4"), "Output must end in .avi"),
    ],
    ids=["no-input", "missing-input", "unknown-option", "two-inputs", "fps", "gop", "frames", "size", "bitrate", "output-extension"],
)
def test_convert_refuses_bad_arguments_before_running_ffmpeg(tmp_path, args, message):
    """These checks run before ffmpeg or Docker is looked for, so they need neither."""
    source = tmp_path / "in.mp4"
    source.write_bytes(b"")
    result = sh(CONVERT, *(a.format(input=source, dir=tmp_path) for a in args))
    assert result.returncode == 1 and message in result.stdout + result.stderr


needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe not installed")


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """A 4 s test clip with an audio track (the conversion must drop it)."""
    src = tmp_path_factory.mktemp("convert") / "clip.mp4"
    lavfi = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-f", "lavfi", "-i", "sine=frequency=440"]
    assert sh("ffmpeg", "-v", "error", *lavfi, "-t", "4", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(src)).returncode == 0
    return src


def streams(path, *, count_frames=False):
    """All streams of a file as ffprobe describes them."""
    extra = ["-count_frames"] if count_frames else []
    out = sh("ffprobe", "-v", "error", *extra, "-show_entries", "stream", "-of", "json", str(path)).stdout
    return json.loads(out or "{}").get("streams", [])


@pytest.fixture(scope="module")
def converted(clip):
    out = clip.parent / "out.avi"
    result = sh(CONVERT, str(clip), "-o", str(out), "-s", "640x360", "-g", "30", "-n", "60", "-r", "30", "-p", "ultrafast", "-f")
    assert result.returncode == 0, result.stdout + result.stderr
    return out


@needs_ffmpeg
def test_convert_makes_the_documented_avi(converted):
    found = streams(converted, count_frames=True)
    assert [s["codec_type"] for s in found] == ["video"], "the output must have no audio"
    video = found[0]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"], video["r_frame_rate"]) == (640, 360, "30/1")
    assert int(video["nb_read_frames"]) == 60, "-n 60 must give exactly 60 frames so all loops have the same length"


@needs_ffmpeg
def test_convert_puts_a_keyframe_at_every_gop_so_the_loop_point_is_clean(converted):
    flags = sh("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=flags", "-of", "csv=p=0", str(converted)).stdout.split()
    assert [i for i, f in enumerate(flags) if f.startswith("K")] == [0, 30]


@needs_ffmpeg
def test_convert_will_not_overwrite_without_force(clip, tmp_path):
    out = tmp_path / "out.avi"
    out.write_text("keep me")
    result = sh(CONVERT, str(clip), "-o", str(out), "-n", "10", "-g", "10", "-p", "ultrafast")
    assert result.returncode == 1 and "use --force" in result.stderr and out.read_text() == "keep me"


@needs_ffmpeg
def test_convert_refuses_more_frames_than_the_input_has(clip, tmp_path):
    result = sh(CONVERT, str(clip), "-o", str(tmp_path / "o.avi"), "-n", "1000", "-r", "10")
    assert result.returncode == 1 and "more than the input provides" in result.stderr


@needs_ffmpeg
def test_convert_names_the_output_after_the_input_by_default(clip, tmp_path):
    copy = tmp_path / "clip.mp4"
    shutil.copy(clip, copy)
    fast = ("-g", "10", "-n", "10", "-r", "10", "-p", "ultrafast")
    assert sh(CONVERT, str(copy), *fast).returncode == 0
    assert (tmp_path / "clip.avi").is_file()
    assert sh(CONVERT, str(tmp_path / "clip.avi"), *fast).returncode == 0
    assert (tmp_path / "clip_converted.avi").is_file(), "an .avi input must not be overwritten"


@needs_ffmpeg
@pytest.mark.parametrize("name", ["front", "bottom", "back"])
def test_the_shipped_sample_videos_have_the_format_the_pipelines_read(name):
    found = streams(repo.VA / "resources/videos" / f"uav_sample_{name}.avi")
    assert [(s["codec_type"], s["codec_name"], s["pix_fmt"]) for s in found] == [("video", "h264", "yuv420p")], found


# ── update_device_gids.sh (make init / pymav-up) ──────────────────────────────


def update_gids(tmp_path, **values):
    """Run the script on a .env of root-owned devices with `values` on top; return the .env file."""
    env = tmp_path / ".env"
    env.write_text("".join(f"{k}={v}\n" for k, v in {**ROOT_OWNED_DEVICES, **values}.items()))
    result = sh(GIDS, env={"ENV_FILE": str(env)})
    assert result.returncode == 0, result.stderr
    return env


def gids(tmp_path, **devices):
    values = repo.env_keys(update_gids(tmp_path, **devices))
    return [values[k] for k in GID_KEYS]


def test_the_gid_update_needs_an_env_file(tmp_path):
    result = sh(GIDS, env={"ENV_FILE": str(tmp_path / "missing")})
    assert result.returncode == 1 and "run 'make init' first" in result.stderr


def test_missing_or_root_owned_devices_get_four_different_unused_placeholders(tmp_path):
    """Compose rejects a group_add list with the same number twice; /dev/null (root) must never add group 0."""
    assert gids(tmp_path, GPU_DEVICE="/dev/does-not-exist", GPU_RENDER_DEVICE="/dev/also-missing") == PLACEHOLDERS


def test_devices_in_the_same_group_do_not_repeat_the_number(tmp_path):
    render, card = tmp_path / "render", tmp_path / "card"
    render.write_text("")
    card.write_text("")
    mine = os.stat(render).st_gid
    found = gids(tmp_path, GPU_DEVICE=card, GPU_RENDER_DEVICE=render)
    if mine == 0:  # running as root: the files are root-owned, like /dev/null
        assert found == PLACEHOLDERS
    else:
        assert found == [str(mine)] + PLACEHOLDERS[:3], "the card shares the render group, so it gets a placeholder"


def test_running_the_gid_update_twice_changes_nothing(tmp_path):
    assert gids(tmp_path) == gids(tmp_path)


def test_existing_gid_lines_are_replaced_not_appended(tmp_path):
    env = update_gids(tmp_path, NPU_GID="44")
    keys = [line.split("=")[0] for line in env.read_text().splitlines()]
    assert sorted(k for k in keys if k.endswith("_GID")) == sorted(GID_KEYS)


# ── calc_stream_density.sh (run-uav-benchmarks.md) ────────────────────────────


def test_benchmark_help_lists_its_options_and_an_unknown_option_fails():
    help_ = sh(BENCH, "--help")
    assert help_.returncode == 0 and "Usage" in help_.stdout + help_.stderr
    for option in ("-d", "-c", "-cd", "-n"):
        assert option in help_.stdout + help_.stderr, option
    assert sh(BENCH, "--definitely-not-an-option").returncode != 0


def test_benchmark_targets_the_container_names_of_the_compose_file_and_the_resources_models():
    text = BENCH.read_text(encoding="utf-8")
    compose = (repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")
    for name in ("uav-va-nginx", "uav-va-metrics-manager"):
        assert name in text and f"container_name: {name}" in compose
    assert "/home/pipeline-server/resources/models" in text and "/home/pipeline-server/resources/ov_models" in text


def test_benchmark_never_sends_a_metadata_path_outside_resources():
    """The benchmark starts pipelines through REST, and DLSPS refuses a metadata path outside its resources folder."""
    text = BENCH.read_text(encoding="utf-8")
    for match in re.finditer(r'"metadata"\s*:\s*\{[^}]*"path"\s*:\s*"([^"]+)"', text):
        assert match.group(1).startswith("/home/pipeline-server/resources/"), match.group(1)
