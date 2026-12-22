<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Query UAV Footage with a Hermes Agent

A [Hermes](https://github.com/NousResearch/hermes-agent) agent lets an operator ask about the UAV cameras in
plain language: which cameras are online, where a described object appears, how many sightings there were, and
to keep watching for new ones. It reads through the VSS search that the ground station already runs, and cannot
control the UAV, change the cameras or run commands.

A full VSS deployment starts its own MCP server and gateway (`docker/compose.mcp.yaml`); the ground station's
smaller VSS stack does not, so `make up-hermes` adds the same two services. Hermes and the model are
installed with the Agent Harness Installer (AHI), following the setup of the
[Virtual Security Guard](https://github.com/open-edge-platform/metro-ai-suite/tree/main/virtual-security-guard-agent)
(VSG), which already integrates Hermes with VSS. A skill in `uav-ground-station/hermes-skills` (a core file plus
playbook and guardrail references, as in VSG) tells the agent how to use the tools.

The ground station turns VSS summarization off, because VSS cannot summarize live RTSP cameras, so the agent has
search and camera tools only. What a camera described lives in the dashboard's
[Flight Summary](./get-started.md#flight-summary).

Not needed from VSG: its console, its Argus skills (built for building CCTV and floorplans), its own VSS
deployment (a second VSS would not hold the UAV streams), and the API server key and gateway steps (they connect
the VSG console to Hermes).

## 1. Start the MCP server

```bash
make up-hermes DEVICE=CPU          # from uav-ground-station; DEVICE only selects where VSS runs its models
```

It prints the endpoint, `http://<VIZ_HOST_IP>:12345/mcp` (`VSS_MCP_GATEWAY_PORT` changes the port), which has no
authentication: keep `VIZ_HOST_IP` on a trusted network. `VIZ_HOST_IP` must be a non-loopback address, because
the MCP server reaches VSS through it. Without DHCP, set it and `VIZ_PUBLIC_HOST` in `.env` to a static address.
Connect the UAV in the dashboard so its cameras are registered in VSS.

## 2. Install Hermes and the model

On a host other than the UAV Vision Analytics host (the model competes with the captioner for memory and the
GPU), run [steps 1 and 3 of the VSG prerequisite guide](https://github.com/open-edge-platform/metro-ai-suite/blob/main/virtual-security-guard-agent/docs/user-guide/get-started/set-up-prerequisite-stack.md#3-install-the-hermes-agent-server-and-openvino-model-server)
with a model from [Choose the model](#choose-the-model). Then point Hermes at it, with the served name:

```bash
hermes config set model.provider custom
hermes config set model.base_url http://<hermes-host-ip>:8010/v1
hermes config set model.default <served-model-name>
```

Behind a proxy, put the Hermes host and the ground-station host in `NO_PROXY` and `no_proxy` first, or requests
fail with `403 Access Denied`.

## 3. Register VSS and install the skill

```bash
./install.sh mcp register vss http://<ground-station-host>:12345/mcp hermes     # from the AHI directory

mkdir -p ~/.hermes/skills/uav && rm -rf ~/.hermes/skills/uav/uav-mission-footage
cp -r <path-to>/uav-ground-station/hermes-skills/uav-mission-footage ~/.hermes/skills/uav/
hermes config set mcp_servers.vss.tools.exclude '[vss_add_stream, vss_update_stream, vss_remove_stream, vss_index_video]'
```

The exclusion keeps the agent from changing the cameras that the ground station registers and reconciles. Run
it after every `mcp register`, which rewrites the entry and drops it. If a
Hermes gateway runs (`hermes gateway status`), run `hermes gateway restart` after any change to the MCP servers
or skills: it keeps its own MCP connections and can serve a stale view (`... is not a known tool name`).

## 4. Check and use

```bash
hermes mcp list                  # vss shows "-4 excluded"
hermes mcp test vss              # lists the search and stream tools, and no summarize tools
hermes skills list               # lists uav-mission-footage
hermes chat -Q -s uav-mission-footage -t skills,vss --reasoning none -q "which cameras are online?"
```

`-Q` answers and exits; without it, `-q` starts an interactive session with that question. `-s` loads the skill,
and `-t skills,vss` offers only the skills (the skill reads its reference files through them) and the VSS tools,
which removes the shell, file and browser tools; keep `vss` in the list. `--reasoning none` skips the model's
thinking tokens and shortens answers.

How to read an answer: search ranks detected objects by visual similarity and always returns the nearest ones,
even when nothing matches. The `label` is what the detector saw; details in the question, such as colour or make,
are not confirmed, so open the linked clip. `score` is relative to the best hit (the best is always 1);
`raw_score` is the absolute similarity.

Example questions: "Find a white van on the front camera between 14:00 and 15:00" (VSS filters by ingest time),
"How many people were seen on the front camera in the last 15 minutes?" (sightings, not distinct people), "Keep
watching for that van".

## Choose the model

| Host | Model |
|---|---|
| 64 GB RAM | `OpenVINO/Qwen3.6-35B-A3B-int4-ov`, which the VSG guide recommends: about 3 billion active parameters, reliable at tool calls |
| 16 to 32 GB RAM | `OpenVINO/Qwen3.5-4B-int4-ov` (about 3.6 GB) to evaluate; smaller models more often malform tool calls or skip steps, so check their answers against the linked clips |
| Any | A remote OpenAI-compatible endpoint: `hermes config set model.base_url <url>` |

The model must return structured tool calls. AHI's own default model is `OpenVINO/Qwen3.5-9B-int8-ov`. The model server picks the tool-call parser from the model (`Auto-detected tool_parser: ...` in its log), but a parser does not make a model call tools: a model that answers "here is how to call the function" instead of calling it cannot drive this skill.

An answer takes as long as the model needs to read the prompt, once for every tool step, so it grows with the
model size, with a CPU instead of a GPU, with the size of each tool result (the skill asks for a small search
`limit`), and with other requests sharing the model server. The VSG guide expects "several seconds to a few
minutes" per reply. Hermes needs no internet at run time
once the Docker images, the model exported by AHI and the VSS models are staged on the host; its installers do.

## Stop and remove

```bash
make down-hermes                    # ground station, VSS and the MCP server (make clean-vss-index also deletes the index)
docker stop agent-harness-install-ovms agent-harness-install-ir     # the AHI containers restart on boot
hermes gateway stop                 # the gateway is a user service that outlives the uninstall
./uninstall.sh --harness hermes     # from the AHI directory; --delete-models also deletes the model
```

After a reinstall, repeat steps 2 to 4, then run `hermes gateway restart`.

## Sharing a Hermes host with VSG

`~/.hermes/SOUL.md` is one file per Hermes profile. A fresh install has Hermes's generic text, and the VSG
installer replaces it with the Argus persona. The UAV skill does not use `SOUL.md`; it carries its own rules,
and `-s uav-mission-footage` loads them. Argus's `SOUL.md` tells the agent to load the VSG skill for any camera
request, so do not combine the two in one file. Give each app its own profile, an isolated Hermes with its own
`SOUL.md`, skills, MCP servers and model: `hermes profile create uav --clone-from default`, then edit that
profile's files, and `hermes profile use` or `hermes profile alias` to select it.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `hermes: command not found` | `export PATH="$HOME/.local/bin:$PATH"` |
| `ProviderNotConfiguredError`, or `Unknown model` | Set `model.provider`, `model.base_url` and `model.default` to the served name (step 2). |
| `403 Access Denied` | The request went through the proxy: add the host to `NO_PROXY` and `no_proxy`. |
| `Internal server error`, or `Provider stream returned an error event` | The model server crashed or timed out. If the router log (`docker logs agent-harness-install-ir`) shows `Connection timed out after 600.0 seconds`, the model is too slow: check `free -h` for full swap, and remove unused models (the model server loads every exported model): `./install.sh models remove <name>`. If `dmesg` shows `i915 ... context reset due to GPU hang` (and the model server log `CL_OUT_OF_RESOURCES`), serve on the CPU: set `device: "CPU"` in `~/.agent-harness-install/models/OpenVINO/<model>/graph.pbtxt` and run `docker restart agent-harness-install-ovms`. |
| `Gateway starting: deadline` | The gateway cannot start. Run `journalctl --user -u hermes-gateway -n 40`. `FileNotFoundError` means it still runs from files removed by an uninstall; `DeletedWalGenerationError` means an old Hermes process still holds the removed `~/.hermes/state.db`. End old processes (`pgrep -af hermes`), then run `hermes gateway stop` and `hermes gateway start`. |
| `... is not a known tool name`, or no VSS tool | Run `hermes gateway restart`, then `hermes mcp test vss`. |
| The agent describes how to call a tool, repeats the skill's steps, or lists cameras no tool returned | The model did not emit tool calls. The model server returns tool calls only for a model it has a parser for (`docker logs agent-harness-install-ovms 2>&1 \| grep tool_parser`), and some models still skip them when offered many tools. Use a model with reliable tool calling (see [Choose the model](#choose-the-model)); skill wording cannot add that. |
| `vss` shows `all` in `hermes mcp list` | Run the `hermes config set ...exclude` command from step 3 again. |
| `tool_call 'calls' is not valid JSON` | The model malformed the bridge call. Offer the VSS tools directly: `hermes config set tools.tool_search.enabled off` (larger tool definitions in every call), then `hermes gateway restart`. |
| A camera is `reconnecting` in VSS | A fault on the UAV host: [camera stays `reconnecting`](../uav-vision-analytics/troubleshooting.md#a-camera-stays-reconnecting-in-vss-while-its-pipeline-is-running). |
