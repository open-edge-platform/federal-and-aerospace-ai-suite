<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Hermes skill for the UAV Ground Station

This folder holds what a [Hermes](https://github.com/NousResearch/hermes-agent) agent needs to answer questions
about the UAV footage: the `uav-mission-footage` skill and `install.sh`. The MCP servers it calls start with
`make up-hermes` (see `../docker-compose-hermes.yml` and `../uav-mcp/server.py`).

| File | Purpose |
|---|---|
| `uav-mission-footage/SKILL.md` | The procedures, tool names and guardrails the agent follows. |
| `uav-mission-footage/references/` | Guardrails with refusal wording, and search tactics with failure handling, which the agent reads on demand. |
| `install.sh` | Installs the skill into `~/.hermes/skills/uav`, excludes the VSS stream-management tools and restarts the gateway. `--exclusive` moves the other skills aside; `--no-restart` skips the restart. |

Full setup, model choice, offline use, removal and troubleshooting:
[Query UAV Footage with a Hermes Agent](../../uav-vision-analytics/docs/user-guide/uav-ground-station/hermes-agent.md).

Quick start, after `make up-hermes DEVICE=CPU` and installing Hermes with the Agent Harness Installer:

```bash
./install.sh mcp register vss http://<ground-station-host>:12345/mcp hermes     # from the installer directory
./install.sh mcp register uav http://<ground-station-host>:3003/mcp hermes
./install.sh                                                                    # from this directory
hermes chat -s uav-mission-footage -t skills,vss,uav --reasoning none -q "which cameras are online?"
```
