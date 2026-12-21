# Infrastructure AI Agent Integration

The Open Edge Platform Infrastructure software ships with a set of agent skills that let you run
platform workflows through natural language, using GitHub Copilot or Claude Code. Instead of
manually running scripts and commands, describe the outcome you want and the agent takes care
of the rest.

## Available Skills

Skills are split into two categories:

1) Skills that could be used to modify power or thermal-related knobs on running system or quickly run benchmarks to validate that settings are applied correctly and work as intended are stored in `edge-node-infrastructure-blueprint`.
2) Skills to build or modify ISO image by modifying existing template are stored in `image-composer-tool`.

To see how to use skills, refer to [skills installation documentation](#how-to-use-skills) later in documentation.

### Edge-node-infrastructure-blueprint

If the repository is not present locally, start by cloning it:

```shell
git clone https://github.com/open-edge-platform/edge-node-infrastructure-blueprint.git
cd edge-node-infrastructure-blueprint
```

The following skills are in the `skills` directory:

| Skill | What it does |
| --- | --- |
| `set-power-profile` | Sets the platform power envelope — a named profile (LowPower 10 W, BalancedLow 15 W, BalancedHigh 20 W, Performance 25 W, MaxPerformance) or a custom PkgWatt (PL1) / SysWatt (psys) envelope with burst ratio and time window |
| `set-thermal-profile` | Sets the `thermald` thermal escalation policy — generates, validates, applies, and verifies staged Fan/Processor/powerclamp trip points (cool, warm, hot, thermal-max, or custom) |
| `monitor-power-thermal` | Monitors package temperature and RAPL power domains and logs results (`pt_mon.txt`) |
| `generate-platform-stress` | Generates configurable CPU and integrated-GPU load with stress-ng — control worker count, per-CPU load percentage, GPU worker count, and duration |
| `generate-openvino-stress` | Generates sustained AI inference load on CPU, GPU, or NPU using OpenVINO™ `benchmark_app` in a K3s pod or Docker container for realistic power/thermal qualification |
| `combined-power-thermal-profiling` | Orchestrates a full profiling session — chains set-power-profile → set-thermal-profile → monitor-power-thermal → generate-platform-stress and emits one consolidated enclosure report with a throttle/headroom verdict |

### Image-composer-tool

If the repository is not present locally, start by cloning it:

```bash
git clone https://github.com/open-edge-platform/image-composer-tool.git -b release/ict-2026.3
cd image-composer-tool
```

The following skills are in the `.github/skills` directory:

| Skill | What it does |
| --- | --- |
| `image-composer-build` | Builds a host OS image using the Image Composer Tool or ISO based curation |
| `image-composer-custom` | Create custom disk image templates by extending canonical base templates with additional packages, repositories, and metadata — without touching the original image-templates/ directory |
| `image-composer-list-os` | List all buildable OS targets and template details from image-templates/. Use when users ask what OSes, distros, arches, or image types are available. |

## How to Use Skills

Open GitHub Copilot Chat or Claude Code in the repository workspace and describe what you want in natural language. The agent matches your request to the appropriate skill, asks for any missing inputs, then runs the workflow. These skills have been verified from a developer system and, where applicable, against a provisioned target system.

Quick setup example (GitHub Copilot CLI on target host):

```bash
curl -fsSL https://gh.io/copilot-install | sudo bash
copilot --version
# Login with github credentials
copilot
# then run /login
```

### Example Prompts

```text
Build an OS image for my Intel Core Ultra system. Use Ubuntu24 for handheld with Docker template.
```

```text
Create a bootable USB artifact using the ICT image at /path/to/image.iso.
```

```text
Validate this provisioned node — check pods, drivers, proxy settings, and GPU VFs.
```

```text
Add sysbench and stress-ng to ict-template only for a debug image variant.
```

### What the Agent Does

For every skill invocation the agent follows this fixed sequence:

1. **Collects required inputs** — prompts for anything not provided in the request
2. **Runs preconditions** — verifies the environment is ready before making any changes
3. **Executes steps** — runs the workflow, pausing for confirmation before any privileged or destructive action
4. **Validates results** — confirms the expected artifacts or system state are present
5. **Reports outcome** — returns artifact paths, validation status, and troubleshooting notes on failure

> [!NOTE]
> The agent will never proceed past a failed precondition or skip the validation step.

## Example

Fedaero applications are often running on battery-powered devices, so configuration of [power-efficient profile](power-and-thermal-profiles.md) could be extremely useful:

Open AI console (such as Copilot or Claude Code) and start with prompt:

```text
Configure current machine to run on LowPower profile.
```

The agent responds with output like this:

```text
 ● Ran 1 command, used 1 tool
 Planned: LowPower → PkgWatt 10 W, burst 1.25 (PL2 12.5 W), SysWatt 10 W (psys supported), tau 28 s. Current PL1 is 30 W. Applying now       ┃
 (restarts intel_lpmd for ~2 s).

 ● Asked user Apply the LowPower profile (PkgWatt 10W, burstRatio 1.25) on this host?                                                 1m 36s ┃
   └ Apply?: true
 ● Apply LowPower and snapshot · 6s
 The machine is now on the LowPower profile, and the script exited with code 0.
 ┌──────────────────────┬─────────────────────────────────────────────────────────────────────┐
 │ Item                 │ Value                                                               │
 ├──────────────────────┼─────────────────────────────────────────────────────────────────────┤
 │ Package (PkgWatt)    │ PL1 10 W, PL2 12.5 W (burst ratio 1.25), PL1 tau 28 s               │
 │ Package limit before │ PL1 30 W, PL2 80 W                                                  │
 │ psys (SysWatt)       │ PL1 10 W, PL2 12.5 W; the platform supports psys                    │
 │ CPU tuning           │ EPP 179, EPB 10, ITMT off, intel_lpmd in AUTO state                 │
 │ Post-change check    │ Package PL1 and PL2 read back as 10 W and 12.5 W, with RAPL enabled │
 └──────────────────────┴─────────────────────────────────────────────────────────────────────┘

 • Reboot: the power cap resets to firmware defaults on reboot.                                                                              ┃
 • Config backup: the script rewrote the  intel_lpmd  config, which stays on disk. The original is saved as                                  ┃
    /usr/local/etc/intel_lpmd/intel_lpmd_config_F6_M204.xml.orig .                                                                           ┃
 • cTDP: the script also set the cTDP level to 0 (Nominal, 25 W).                                                                            ┃
 • Rollback: re-run  set_power_profile.sh  with a higher profile, or restore the  .orig  config and restart  intel_lpmd.service .
```

As it can be seen in output, agent automatically detected current settings with `PL1=30W`, selected correct `LowPower` profile and asked user if that profile could be applied to current machine. After receiving confirmation, profile was applied and agent performed validation of applied settings and confirmed that `PL1=10W` settings are configured.
Manual check using `pt_mon.sh` script shows that `SysWatt` is slightly less than configured `10W` for `LowPower` profile:

```shell
PkgTmp  PkgWatt CorWatt GFXWatt RAMWatt SysWatt
52      5.63    2.91    0.00    1.06    9.92
53      5.67    2.93    0.00    1.06    9.95
52      5.62    2.91    0.00    1.06    9.97
53      5.74    3.02    0.00    1.06    9.95
```
