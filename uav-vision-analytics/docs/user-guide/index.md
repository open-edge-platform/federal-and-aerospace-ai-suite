# Uncrewed Aerial Vehicle (UAV) Blueprint

<!--hide_directive
<div class="component_card_widget">
  <a class="icon_github" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/tree/release-2026.3.0/uav-vision-analytics">
     GitHub
  </a>
  <a class="icon_document" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/release-2026.3.0/uav-vision-analytics/README.md">
     Readme
  </a>
  <a class="icon_download" href="https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases">
     Download Package
  </a>
</div>
hide_directive-->

UAV Blueprint demonstrates how AI-based object detection can be integrated with UAV
flight controller telemetry on a companion compute platform. It provides two applications that
run on top of the Edge Node Infrastructure software - an edge computing platform, which
enables hardware acceleration capabilities. See
[Reference Applications](./applications.md) for documentation of:

- [UAV Vision Analytics](./uav-vision-analytics/index.md) and
- [UAV Ground Station](./uav-ground-station/index.md).

![UAV drone](./_assets/fedaero-drone.svg)

## Installation Guide

Follow the steps below to set up and run the UAV Blueprint:

1. [Infrastructure Setup](./infrastructure-setup.md) — Prepare the target for [UAV Analytics](./infrastructure/uav-vision-analytics-infrastructure.md) or the [UAV Ground Station](./infrastructure/uav-ground-station-infrastructure.md), with Installation on Ubuntu or a Customized Image.
2. [Reference Applications](./applications.md) — Install, operate, and customize
   UAV Vision Analytics, and optionally add the UAV Ground Station to view the cameras from a
   separate machine.
3. [Benchmarks](./benchmark.md) — Measure stream density and hardware utilization.

Alternatively, on an Ubuntu 24.04 target, use [Installation on Ubuntu](./infrastructure/uav-vision-analytics/installation-on-ubuntu.md) to
install and start the UAV Vision Analytics application with the OEP CLI Installer in place of
steps 1–2.

## AI Agent Skills

This application supports AI agent skills for GitHub Copilot and compatible coding agents.
Skills cover operational tasks (running pipelines, benchmarking, troubleshooting) and
application creation (scaffolding new Pymavlink or UAVSDK stacks). See
[Agent SKILLs](agents.md) for details.

## Intended and Responsible Use

### Intended Use

This project is intended to demonstrate the capabilities of Intel Edge AI for UAV object detection and live telemetry overlay. It is provided for reference and demonstration purposes only and is not intended to be deployed as-is or for alternate use cases or applications. `nginx` consolidates host-facing traffic behind a single reverse proxy and terminates TLS using a self-signed certificate, but the application does not implement authentication/authorization between the app and external interfaces, and network exposure is LAN-wide by default. Additional security measures should be provided by the solution builder.

### Responsible Use

Intel is committed to respecting human rights and avoiding complicity in human rights abuses.
See [Intel's Global Human Rights Principles](https://www.intel.com/content/www/us/en/policy/policy-human-rights.html).
Intel's products and software are intended only to be used in applications that do not cause
or contribute to a violation of an internationally recognized human right.

If you or anyone on your team becomes aware of instances of potentially inappropriate use,
regardless of severity, notify
[responsible-ai@intel.com](mailto:responsible-ai@intel.com) or use the
[Ethics Reporting Portal](https://www.intel.com/content/www/us/en/corporate-responsibility/ethics-and-compliance.html)
immediately.

<!--hide_directive
:::{toctree}
:hidden:

Infrastructure Setup <./infrastructure-setup.md>
Reference Applications <./applications.md>
Benchmarks <./benchmark.md>
Agent SKILLs <./agents.md>
Release Notes <./release-notes.md>

:::
hide_directive-->
