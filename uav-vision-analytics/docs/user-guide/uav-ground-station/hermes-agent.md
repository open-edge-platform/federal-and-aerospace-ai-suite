<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Query UAV Footage with a Hermes Agent

A [Hermes](https://github.com/NousResearch/hermes-agent) agent lets an operator ask questions about the UAV
cameras in plain language: which cameras are online, what a camera has seen in the last hour, where a described
object appears, how many sightings there were, and to keep watching for new ones. The agent reads from the
ground station; it cannot control the UAV, change the cameras or run commands.

The integration reuses three existing parts:

| Part | Role |
|---|---|
| Video Search and Summarization (VSS) MCP server | Search, live watch and frame lookup over the footage that the ground station indexes. |
| UAV MCP server (`uav-ground-station/uav-mcp`) | The connected UAVs and cameras, and the Flight Summary built from the live scene captions. |
| [Agent Harness Installer](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/agent-harness-install/index.html) (AHI) | Installs Hermes, serves the language model with the OpenVINO™ model server, and registers the MCP servers. |

```mermaid
flowchart LR
    Operator --> Hermes
    Hermes -->|model requests| Router[Inference Router] --> OVMS[OpenVINO model server]
    Hermes -->|MCP| VSSMCP[VSS MCP server]
    Hermes -->|MCP| UAVMCP[UAV MCP server]
    VSSMCP --> VSS[VSS search]
    UAVMCP --> Backend[Ground station backend]
    Backend --> UAV[UAV host]
    VSS --> UAV
```

## Requirements

- The [UAV Ground Station](./get-started.md) with [VSS search](./get-started.md#vss-search), connected to a UAV host.
- A host for Hermes and its language model. Use a different host from the UAV Vision Analytics stack: the model
  competes with the scene captioner for memory and the integrated GPU.
- The model, its key-value cache and any VSS models on the same host share system memory when the GPU is
  integrated. See [Choose the model](#choose-the-model).
- Docker, internet access for the installers (see [Offline use](#offline-use)), and for Hermes the
  [AHI requirements](https://docs.openedgeplatform.intel.com/dev/edge-ai-libraries/agent-harness-install/index.html).

## 1. Start the MCP servers

From `uav-ground-station`:

```bash
make up-hermes DEVICE=CPU
```

`up-hermes` runs `up-vss` and adds VSS's gateway and MCP server and the UAV MCP server. The command prints the
two endpoints:

| Endpoint | Variable | Default |
|---|---|---|
| `http://<VIZ_HOST_IP>:12345/mcp` (VSS) | `VSS_MCP_GATEWAY_PORT` | `12345` |
| `http://<VIZ_HOST_IP>:3003/mcp` (UAV) | `UAV_MCP_PORT` | `3003` |

`DEVICE` only selects where VSS runs its embedding and detection models; it does not affect the Hermes model.
Connect the UAV in the dashboard: the Flight Summary only has captions from connected UAVs.

Neither endpoint has authentication. Keep `VIZ_HOST_IP` on a trusted network. See
[Network address](#network-address) for what `VIZ_HOST_IP` must be.

## 2. Install Hermes and serve the model

Run these on the Hermes host. AHI is self-contained, so clone only it:

```bash
git clone --filter=blob:none --sparse --depth 1 --branch v2026.3.0-rc3 \
  https://github.com/open-edge-platform/edge-ai-libraries.git
git -C edge-ai-libraries sparse-checkout set frameworks/agent-harness-install
cd edge-ai-libraries/frameworks/agent-harness-install
export MODEL=OpenVINO/Qwen3.5-4B-int4-ov              # see "Choose the model"
export SERVED_MODEL="${MODEL##*/}"
HARNESS_ADVERTISED_HOST=<hermes-host-ip> ./install.sh --harness hermes --runtime host --model "$MODEL"
```

`HARNESS_ADVERTISED_HOST` and `--runtime host` answer the installer's two prompts. If the installer installed
Node.js, run `source ~/.nvm/nvm.sh` or open a new terminal. Hermes is installed in `~/.local/bin`; if
`hermes` is not found, run `export PATH="$HOME/.local/bin:$PATH"`.

The installer does not point Hermes at the model. Set it, using the served name without the `OpenVINO/` prefix:

```bash
hermes config set model.provider custom
hermes config set model.base_url http://<hermes-host-ip>:8010/v1
hermes config set model.default "$SERVED_MODEL"
./install.sh status
```

Behind a proxy, export `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` before the installer, and include the Hermes
host and the ground-station host in `NO_PROXY` and `no_proxy`. Otherwise requests to the model and the MCP
servers go through the proxy and fail with `403 Access Denied`.

## 3. Register the MCP servers and install the skill

```bash
./install.sh mcp register vss http://<ground-station-host>:12345/mcp hermes
./install.sh mcp register uav http://<ground-station-host>:3003/mcp hermes
cd <path-to>/uav-ground-station/hermes-skills
./install.sh
```

`hermes-skills/install.sh`:

- copies the `uav-mission-footage` skill to `~/.hermes/skills/uav`, replacing an earlier copy;
- excludes `vss_add_stream`, `vss_update_stream`, `vss_remove_stream` and `vss_index_video` from the `vss`
  server, because the ground station registers and reconciles its own cameras in VSS and the agent must not
  change them;
- restarts the Hermes gateway if it runs (`--no-restart` skips this).

Hermes loads every skill under `~/.hermes/skills`, including the bundled ones, and they compete for the
model's attention. `./install.sh --exclusive` moves them to `~/.hermes/skills.removed.<timestamp>`; move one back
to restore it. Do not use `--exclusive` on a host that also runs another agent, such as the Virtual Security
Guard.

Run the script again after registering a server, after `hermes update`, and whenever the skill changes.

## 4. Verify

```bash
hermes mcp list                  # vss shows "-4 excluded"; uav shows "all"
hermes mcp test vss
hermes mcp test uav
hermes skills list               # lists uav-mission-footage
./scripts/smoke-test-hermes.sh   # from uav-ground-station: tools, exclusions, log and memory checks
```

The smoke test inspects the ground-station containers, so run it on a host that has both the Hermes command
and those containers.

## Use the agent

```bash
hermes chat -s uav-mission-footage -t skills,vss,uav --reasoning none -q "which cameras are online?"
```

Example questions:

- "Which cameras are online, and which of them produce captions?"
- "What has the front camera seen in the last hour?"
- "Find a white van on the front camera between 14:00 and 15:00." (VSS indexes by ingest time.)
- "How many people were detected on the front camera in the last 15 minutes?" The answer is a number of
  sightings, not of distinct people.
- "Keep watching for that van." and "Stop watching."

What the options do:

- `-t skills,vss,uav` enables only the skills and the two MCP servers. By default Hermes sends 18 tool
  definitions (about 8,000 tokens) with every model call; this list sends 6 (about 2,300 tokens) and removes the
  shell, file and browser tools. Keep `vss` and `uav` in the list: `-t skills` alone leaves no way to call an MCP
  tool. Use the same toolsets for any other Hermes entry point, or turn the unused ones off with `hermes tools`
  (this applies to all your Hermes sessions).
- `--reasoning none` skips the model's thinking tokens, which shortens every answer. A small model can be less
  reliable without them; check an important answer against the dashboard.

## Choose the model

The agent must call tools with valid arguments, read the results correctly and follow a strict procedure.

| Host | Model | Notes |
|---|---|---|
| 64 GB RAM, integrated or discrete GPU | `OpenVINO/Qwen3.6-35B-A3B-int4-ov` | The model the [Virtual Security Guard guide](https://github.com/open-edge-platform/metro-ai-suite/blob/main/virtual-security-guard-agent/docs/user-guide/get-started/set-up-prerequisite-stack.md) recommends: a mixture-of-experts model with about 3 billion active parameters, quick and reliable at tool calling. That guide validates it on a Core™ Ultra Series 3 host with 64 GB. |
| About 16 to 32 GB RAM | `OpenVINO/Qwen3.5-4B-int4-ov` (about 3.6 GB) | Runs the procedures in this guide. It more often passes wrong arguments, misreads a result or contradicts itself, so use it to evaluate, not for decisions. |
| Any | A remote OpenAI-compatible endpoint | `hermes config set model.base_url <url>`; the host then needs no model memory. |

A 9B int8 model (about 10 GB) does not fit a 15 GB host that also runs VSS.

Hermes sends about 12,000 tokens per model call by default, and 6,000 with the options above. A model served on
a CPU reads those tokens slowly: allow minutes per answer. A GPU host is much faster.

## Network address

`VIZ_HOST_IP` is the address the stack publishes its ports on and the one the VSS MCP server uses to reach VSS.
It must be a non-loopback address of the ground-station host. With `127.0.0.1` the MCP server connects to
itself and every VSS tool fails.

`make init` picks the address with `ip route get 1.1.1.1` (this needs a default route), then `hostname -I`, and
falls back to `127.0.0.1`. Without a DHCP server or default route, set `VIZ_HOST_IP` and `VIZ_PUBLIC_HOST` in
`.env` yourself:

- a static address on the interface that the UAV and the operators use, or
- `172.17.0.1` (the Docker bridge) for a single-host test; containers reach it, other machines do not.

## Offline use

After a preparation step on a connected host, nothing in this setup needs the internet at run time:

1. Pull the images (`make up-hermes`, AHI's installer) and, for another host, move them with `docker save` and
   `docker load`.
2. Run the AHI installer so the model is exported to `~/.agent-harness-install/models`.
3. Start VSS once, so it downloads and caches its embedding and detection models.
4. Install Hermes; its installer, `nvm` and the model hub need internet.

With `-t skills,vss,uav`, a Hermes chat opened connections only to the model endpoint and the MCP servers; no
connection to a public address was observed (checked with `ss`). Check the same on your host before you rely on
it.

## Stop and remove

```bash
make down-hermes                                  # ground station, VSS and both MCP servers
docker stop agent-harness-install-ovms agent-harness-install-ir    # pause the model server and router
docker start agent-harness-install-ovms agent-harness-install-ir   # bring them back
make clean-vss-index                              # also delete the VSS index and footage
```

`make down-hermes` does not stop the AHI containers: they belong to the installer and restart on boot. To
remove the model server, the router and Hermes, run from the AHI directory:

```bash
./uninstall.sh --harness hermes                   # keeps the downloaded model
./uninstall.sh --harness hermes --delete-models   # also deletes the model
```

This also deletes `~/.hermes`; add `--keep-agent-data` to keep it.

If the AHI installer restarts the Docker daemon (it does when it applies the proxy), containers without a
restart policy, such as the dashboard, stay stopped: run `make up-hermes` again.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `hermes: command not found` | `export PATH="$HOME/.local/bin:$PATH"` and `source ~/.nvm/nvm.sh`. |
| `ProviderNotConfiguredError` | Set `model.provider`, `model.base_url` and `model.default` (step 2). |
| `403 Access Denied` from the provider or an MCP server | The request went through the proxy. Add the host to `NO_PROXY` and `no_proxy`, and check `model.base_url`. |
| `unknown or invalid toolset name: 'uav'` | The `uav` MCP server is not registered (step 3). |
| `Provider stream returned an error event` | The model server failed: `docker logs agent-harness-install-ovms`. |
| Router `Mediapipe graph definition ... not found` | The model server is restarting or loading; wait a minute. |
| `i915 ... context reset due to GPU hang` in `dmesg`, `CL_OUT_OF_RESOURCES` in the model server log | Long prompts hung the integrated GPU while serving `Qwen3.5-4B-int4-ov` on an Intel Core Ultra integrated GPU. Serve on the CPU: set `device: "CPU"` in `~/.agent-harness-install/models/OpenVINO/<model>/graph.pbtxt` and run `docker restart agent-harness-install-ovms`. |
| `vss` shows `all` in `hermes mcp list` | The tool exclusion is missing; run `hermes-skills/install.sh` again. |
| Answers take minutes | See [Choose the model](#choose-the-model); use `-t` and `--reasoning none`, or a GPU or remote model. |
| The agent says a camera has no captions | A detection-only camera has none; `uav_list_cameras` shows `captioning: false`. See [a camera never has captions](../uav-vision-analytics/troubleshooting.md#a-camera-never-has-captions). |
| A camera is `reconnecting` in VSS and the dashboard shows "timed out, retry" | A fault on the UAV host: see [the camera stays `reconnecting`](../uav-vision-analytics/troubleshooting.md#a-camera-stays-reconnecting-in-vss-while-its-pipeline-is-running). |
| Memory and swap are full | The model is too large for the host; see [Choose the model](#choose-the-model). |
