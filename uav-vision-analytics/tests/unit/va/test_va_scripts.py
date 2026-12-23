# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-08, VA-09, VA-11: the helper scripts the guides ask users to run."""
import json
import os
import shutil
import subprocess

import pytest

from lib import repo

SCRIPTS = repo.VA / "scripts"
CONVERT = str(SCRIPTS / "convert_video.sh")
GIDS = str(SCRIPTS / "update_device_gids.sh")
BENCH = str(repo.VA / "benchmark" / "calc_stream_density.sh")


def sh(*cmd, env=None, cwd=None, timeout=120):
    return subprocess.run(list(cmd), capture_output=True, text=True, env={**os.environ, **(env or {})}, cwd=cwd, timeout=timeout)


# ── convert_video.sh (use-your-own-video.md) ──────────────────────────────────

def test_convert_help_lists_every_option_the_guide_uses():
    result = sh(CONVERT, "--help")
    assert result.returncode == 0
    for option in ("--output", "--bitrate", "--fps", "--size", "--gop", "--frames", "--preset", "--no-trim", "--force"):
        assert option in result.stdout, option


def test_convert_needs_an_input_file():
    result = sh(CONVERT)
    assert result.returncode == 1 and "No input file given" in result.stderr + result.stdout


def test_convert_refuses_a_missing_input_and_an_unknown_option():
    assert "Input file not found" in sh(CONVERT, "/nonexistent.mp4").stderr + sh(CONVERT, "/nonexistent.mp4").stdout
    result = sh(CONVERT, "x.mp4", "--bogus")
    assert result.returncode == 1 and "Unknown option: --bogus" in result.stdout + result.stderr


needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe not installed")


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "clip.mp4"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-f", "lavfi", "-i", "sine=frequency=440",
           "-t", "4", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)]
    assert sh(*cmd).returncode == 0
    return src


def probe(path, entries, stream="v:0"):
    out = sh("ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", entries, "-of", "json", str(path)).stdout
    return json.loads(out or "{}")


@needs_ffmpeg
def test_convert_makes_the_documented_avi(source, tmp_path):
    out = tmp_path / "out.avi"
    result = sh(CONVERT, str(source), "-o", str(out), "-s", "640x360", "-g", "30", "-n", "60", "-r", "30", "-p", "ultrafast", "-f")
    assert result.returncode == 0, result.stdout + result.stderr
    stream = probe(out, "stream=codec_name,profile,pix_fmt,width,height,r_frame_rate")["streams"][0]
    assert stream["codec_name"] == "h264" and stream["pix_fmt"] == "yuv420p"
    assert (stream["width"], stream["height"]) == (640, 360) and stream["r_frame_rate"] == "30/1"
    assert not probe(out, "stream=codec_type", stream="a")["streams"], "the output must have no audio"
    frames = int(probe(out, "stream=nb_read_frames", stream="v:0") if False else
                 json.loads(sh("ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                               "stream=nb_read_frames", "-of", "json", str(out)).stdout)["streams"][0]["nb_read_frames"])
    assert frames == 60, "-n 60 must give exactly 60 frames so all loops have the same length"


@needs_ffmpeg
def test_convert_puts_a_keyframe_at_every_gop_so_the_loop_point_is_clean(source, tmp_path):
    out = tmp_path / "out.avi"
    assert sh(CONVERT, str(source), "-o", str(out), "-g", "30", "-n", "60", "-r", "30", "-p", "ultrafast", "-f").returncode == 0
    flags = sh("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=flags", "-of", "csv=p=0", str(out)).stdout.split()
    keyframes = [i for i, f in enumerate(flags) if f.startswith("K")]
    assert keyframes == [0, 30], keyframes


@needs_ffmpeg
def test_convert_will_not_overwrite_without_force(source, tmp_path):
    out = tmp_path / "out.avi"
    out.write_text("keep me")
    result = sh(CONVERT, str(source), "-o", str(out), "-n", "30", "-g", "30", "-p", "ultrafast")
    assert result.returncode != 0 and out.read_text() == "keep me"


@needs_ffmpeg
def test_convert_names_the_output_after_the_input_by_default(source, tmp_path):
    assert sh(CONVERT, str(source), "-g", "30", "-n", "30", "-p", "ultrafast").returncode == 0
    assert (tmp_path / "clip.avi").is_file()
    avi = tmp_path / "clip.avi"
    assert sh(CONVERT, str(avi), "-g", "30", "-n", "30", "-p", "ultrafast").returncode == 0
    assert (tmp_path / "clip_converted.avi").is_file(), "an .avi input must not be overwritten"


@needs_ffmpeg
def test_the_shipped_sample_videos_have_the_format_the_pipelines_read():
    for name in ("front", "bottom", "back"):
        path = repo.VA / "resources/videos" / f"uav_sample_{name}.avi"
        stream = probe(path, "stream=codec_name,pix_fmt,width,height")["streams"][0]
        assert stream["codec_name"] == "h264" and stream["pix_fmt"] == "yuv420p", (name, stream)
        assert not probe(path, "stream=codec_type", stream="a")["streams"]


# ── update_device_gids.sh (make init / pymav-up) ──────────────────────────────

def write_env(tmp_path, **values):
    env = tmp_path / ".env"
    env.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    return env


def read_env(path):
    return repo.env_keys(path)


def test_gids_need_an_env_file(tmp_path):
    result = sh(GIDS, env={"ENV_FILE": str(tmp_path / "missing")})
    assert result.returncode == 1 and "run 'make init' first" in result.stderr


def test_missing_devices_get_four_different_unused_placeholders(tmp_path):
    """Compose rejects a group_add list with the same number twice."""
    env = write_env(tmp_path, GPU_DEVICE="/dev/does-not-exist", GPU_RENDER_DEVICE="/dev/also-missing", NPU_DEVICE="/dev/null", CAMERA_DEVICE_1="/dev/null")
    assert sh(GIDS, env={"ENV_FILE": str(env)}).returncode == 0
    values = read_env(env)
    gids = [values[k] for k in ("GPU_RENDER_GID", "GPU_CARD_GID", "NPU_GID", "CAMERA_GID")]
    assert len(set(gids)) == 4 and all(g.isdigit() and int(g) >= 65501 for g in gids), gids


def test_devices_in_the_same_group_do_not_repeat_the_number(tmp_path):
    render, card = tmp_path / "render", tmp_path / "card"
    render.write_text("")
    card.write_text("")
    env = write_env(tmp_path, GPU_DEVICE=card, GPU_RENDER_DEVICE=render, NPU_DEVICE="/dev/null", CAMERA_DEVICE_1="/dev/null")
    assert sh(GIDS, env={"ENV_FILE": str(env)}).returncode == 0
    values = read_env(env)
    mine = str(os.stat(render).st_gid)
    assert values["GPU_RENDER_GID"] == mine
    gids = [values[k] for k in ("GPU_RENDER_GID", "GPU_CARD_GID", "NPU_GID", "CAMERA_GID")]
    assert len(set(gids)) == 4, f"same group must not appear twice: {gids}"


def test_running_it_twice_changes_nothing(tmp_path):
    env = write_env(tmp_path, GPU_DEVICE="/dev/null", GPU_RENDER_DEVICE="/dev/null", NPU_DEVICE="/dev/null", CAMERA_DEVICE_1="/dev/null")
    sh(GIDS, env={"ENV_FILE": str(env)})
    first = env.read_text()
    sh(GIDS, env={"ENV_FILE": str(env)})
    assert env.read_text() == first


# ── mavlink_listener.py ──────────────────────

def test_listener_options_and_default_port_match_the_router():
    text = (SCRIPTS / "mavlink_listener.py").read_text(encoding="utf-8")
    for option in ('"--port"', '"--filter"', '"--output"'):
        assert option in text
    assert "default=14541" in text, "must listen where mavlink-router broadcasts (main.conf)"


# ── calc_stream_density.sh (run-uav-benchmarks.md) ────────────────────────────

def test_benchmark_help_and_unknown_option():
    help_ = sh(BENCH, "--help")
    assert help_.returncode == 0 and "Usage" in help_.stdout + help_.stderr
    for option in ("-d", "-c", "-cd", "-n"):
        assert option in help_.stdout + help_.stderr, option
    bad = sh(BENCH, "--definitely-not-an-option")
    assert bad.returncode != 0


def test_benchmark_targets_the_same_container_names_and_nginx_as_the_compose_file():
    text = open(BENCH, encoding="utf-8").read()
    compose = (repo.VA / "docker-compose-pymavlink.yml").read_text(encoding="utf-8")
    for name in ("uav-va-nginx", "uav-va-metrics-manager"):
        assert name in text and f"container_name: {name}" in compose
    assert "/home/pipeline-server/resources/models" in text and "/home/pipeline-server/resources/ov_models" in text


def test_benchmark_never_sends_a_metadata_path_outside_resources():
    """P1: the benchmark starts pipelines through REST, so rc3's path validation applies to it as well."""
    text = open(BENCH, encoding="utf-8").read()
    import re
    for match in re.finditer(r'"metadata"\s*:\s*\{[^}]*"path"\s*:\s*"([^"]+)"', text):
        assert match.group(1).startswith("/home/pipeline-server/resources/"), match.group(1)
