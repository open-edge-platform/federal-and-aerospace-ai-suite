# Install and uninstall

## Requirements

| Item | Minimum | Notes |
|---|---|---|
| OS | Ubuntu 24.04 or later | `make prereq` installs the host packages on Ubuntu only. Other Linux distributions work if the items below are installed by hand |
| Docker | Engine 24+ with the Compose v2 plugin | Installed by `make prereq` from download.docker.com when missing; the user is added to the `docker` group |
| Tools | `make`, `bash`, `python3` (3.10+) with `venv`, `curl` | `make` itself must be present; `make prereq` installs the rest |
| Access | `sudo`, once | Only for the steps that are still missing (apt, Docker, `usermod`) |
| Memory | 16 GB (12 GB works with small corpora) | `make check` reports it |
| Disk | 35 GB free | Images ~4 GB, models ~14 GB (Gemma 4 E2B snapshot ~10 GB plus its INT4 IR ~4 GB), ~10 GB more while the LLM is exported, demo ~0.4 GB. With an NPU, each seeded NPU-capable LLM also gets an NPU export (Gemma 4 E2B: ~4.1 GB, Phi-3.5-mini: ~1.9 GB) |
| GPU (optional) | Intel GPU with the `xe` or `i915` driver | Default device for the LLM. Without it, GPU placements are not offered |
| NPU (optional) | Intel NPU with the `intel_vpu` kernel driver (`/dev/accel/accel*`) | Default device for the embedding and reranker. Without it, NPU placements are not offered |

## Install (needs the network once)

```bash
cd documentation-assistant
make prereq        # host setup, .env, images, approved models, provenance check
make demo-prereq   # optional: FAA handbooks for the Demo page (~400 MB)
make check         # prerequisites report, no network
make run           # prints the URL, for example http://127.0.0.1:8090
```

`make prereq` first sets up the host (`scripts/host-setup.sh`; each step is skipped when already
done):

- system packages: `ca-certificates curl gnupg make python3`;
- Docker Engine and the compose plugin (Docker's apt repository), service enabled; with
  `https_proxy` set, a Docker daemon proxy drop-in is written on a fresh install;
- your user in the `docker` group and in the groups that own `/dev/dri/renderD*` and
  `/dev/accel/accel*`. If the `docker` group is new for your session, `make prereq` stops: log out
  and back in (or `newgrp docker`) and run it again.

GPU and NPU kernel drivers are not installed (Ubuntu ships `xe`/`i915` and `intel_vpu`; the
compute runtime is inside the containers). `make check` reports them. The chatqna image includes
the NPU user-space driver (linux-npu-driver v1.39.1, level-zero loader) and OpenVINO 2026.5.0.
The NPU firmware comes from the host (`linux-firmware`); the stock Ubuntu 24.04 firmware works on
Panther Lake. `make run` passes the GPU and NPU device nodes to chatqna-core when they are
present, with the render group recorded in `.env` (`RENDER_GID`).

It then pulls the pinned base images, builds the app images and downloads the approved
models at pinned revisions (`config/models.yaml`). The reranker (and the optional
LLMs and granite embedding) are converted with chatqna-core's own export path (INT8 LLMs); the default LLM,
`google/gemma-4-E2B-it`, is exported by `scripts/export_model.py` as a text-only OpenVINO IR with
NNCF INT4_ASYM weights (about a minute). The default embedding,
`google/embeddinggemma-2`, needs a newer transformers than the chatqna image: a separate
model-export image (`docker/model-export.Dockerfile`, run without network) exports its text path
as an FP32 IR and checks it against sentence-transformers (about half a minute). It then writes
`data/chatqna/model_cache/models.lock.json`. When an NPU is present, each seeded LLM with an
NPU placement also gets an int4 channel-wise export for the NPU in `<model>/npu/` (Gemma 4 through
`scripts/export_model.py`, the others through chatqna-core);
`models.lock.json` lists these files (`npu_files`). Behind a proxy, set
`http_proxy`/`https_proxy` in the shell; they are passed to the builds and the model download only.
To also seed the alternative LLMs: `make prereq EXTRA_MODELS=microsoft/Phi-3.5-mini-instruct,Intel/neural-chat-7b-v3-3,mistralai/Mistral-7B-Instruct-v0.3`
(add `ibm-granite/granite-embedding-125m-english` for the previous embedding).

Finally, `make prereq` checks which devices the chatqna image sees (a one-off container without
network) and writes the default device of each stage to `.env`:

| Variable | Default |
|---|---|
| `DEFAULT_LLM_DEVICE` | GPU, else CPU |
| `DEFAULT_EMBEDDING_DEVICE` | NPU, else GPU, else CPU |
| `DEFAULT_RERANKER_DEVICE` | NPU, else GPU, else CPU |

Values already in `.env` are kept. To detect again, delete these lines and re-run `make prereq`.

Last, `make prereq` starts chatqna-core once with these devices and stops it when it is ready.
chatqna-core saves the compiled models next to them in `data/chatqna/model_cache/`, so the first
`make run` does not compile them again. This matters most on the NPU. A model moved to another
device later (Settings or a benchmark) is compiled on its first start there and then also kept.
`SKIP_WARMUP=1` skips this step; `WARMUP_TIMEOUT` (seconds, default 1800) limits it.

After `make prereq`, the app runs without a network. `make check`, `make run` and `make stop`
make no outbound calls.

## First start

- Open the printed URL, or start **Documentation Assistant** from the desktop app menu. The
  launcher (`scripts/launch.sh`, installed by `make prereq`) starts the app if needed and opens it
  full screen in kiosk mode (Chromium/Chrome/Edge, else Firefox). Leave kiosk mode with Alt+F4.
- The app listens on `127.0.0.1` by default. To reach it from another device, set
  `BIND_ADDRESS=0.0.0.0` (and optionally `HTTP_PORT`) in `.env` and run `make restart`.
  Open it by IP address, or by a host name listed in `ALLOWED_HOSTS` (comma-separated; `make prereq`
  adds this device's own names); the API rejects other host names to block DNS rebinding.
- chatqna-core loads the models in the background (about 1 min on CPU). The models are already
  compiled for the configured devices by `make prereq`; without that step (`SKIP_WARMUP=1`) the
  first start with NPU placements compiles them (on an Intel Core Ultra 7 356H: about 65 s with
  every stage on the NPU, about 20 s on later starts). The header shows the state.

## Daily use

| Command | Effect |
|---|---|
| `make run` / `make stop` / `make restart` | Start, stop, restart |
| `make run EPHEMERAL=1` | Library and database in RAM only; wiped on `make stop` (see [privacy.md](privacy.md)) |
| `make logs` | Follow the logs (no question or document text is logged) |
| `make benchmark` | Benchmark and evaluation report in `reports/` (see [benchmarks.md](benchmarks.md)) |
| `make bench-venv` | Optional, needs network and `python3-venv`: `.venv` with the pinned `tools/requirements.txt` for `tools/extract-metrics.py` and `tools/visualize-metrics.py` |

## Secure configuration

The defaults are the secure configuration. Settings in `.env` that change the exposure:

| Setting | Default | Guidance |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | The app has no login. Use `0.0.0.0` only on a trusted network or behind an access control (see [SECURITY.md](../../SECURITY.md)) |
| `ALLOWED_HOSTS` | this device's host names | Host names (besides IPs and `localhost`) the API accepts. Keep it to names you control; it blocks DNS rebinding |
| `EPHEMERAL` | `0` | `1` keeps the library and database in RAM only (wiped on `make stop`) |
| `ALLOW_EXPERIMENTAL_PLACEMENTS` | `0` | Leave off in production; it offers model/device placements that are not validated |

Fixed by design, do not change: only nginx publishes a port; the backend, chatqna-core and the Docker socket
proxy are on internal networks; the socket proxy allows only inspect and restart of the chatqna container;
containers run as your user with all capabilities dropped and `no-new-privileges`; `.env` is 600 and
`data/app`, `data/chatqna/index` are 700. metrics-manager is a third-party component that needs privileged access
to read platform counters; it has no published port.

## Uninstall

```bash
make stop
make demo-clean   # removes the demo handbooks
make clean        # removes data/ (library, database, models, metrics), .env, .venv, app images
```

`make clean` keeps Docker, drivers, group memberships and the pulled base images. Remove the base images listed in
`config/images.env` with `docker image rm` if you no longer need them.
