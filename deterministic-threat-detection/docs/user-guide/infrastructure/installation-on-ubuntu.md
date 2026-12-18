<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Installation on Ubuntu

This guide installs the Mission Sensing Service Blueprint, with the Deterministic Threat
Detection application, on an Ubuntu 24.04 target using the
[Open Edge Platform (OEP) CLI Installer](https://docs.openedgeplatform.intel.com/2026.3/OEP-articles/oep-cli-installer/index.html)
(`openedge-cli`). It is a single self-contained shell script that installs the Intel Edge Pack
components and downloads the application without the need for manual OS image build.

For more detailed information on Edge Pack, and its support for different Ubuntu versions
and hardware requirements, refer to
[Edge Pack documentation](https://docs.openedgeplatform.intel.com/2026.3/platform-software/edge-pack/index.html).

## Prerequisites

- Ubuntu 24.04 LTS target with Internet access (or a [configured proxy](#proxy-configuration-optional)).
- Curl installed (your distribution may come without it).
- Sudo access on the target. The installer prompts for the sudo password unless
  `SUDO_PASSWORD` or `SUDO_ASKPASS` is set, or passwordless sudo is granted.
- Run the install, remove and start steps on machine-1 only: `make up` copies what the other
  machines need. See [System Requirements](./system-requirements.md) for the
  machines and the switch.

### Proxy configuration (Optional)

If system needs a proxy to download packages, configure a system-wide proxy:

```bash
sudo tee -a /etc/environment <<'EOF'
http_proxy=http://proxy.example.com:port
https_proxy=http://proxy.example.com:port
HTTP_PROXY=http://proxy.example.com:port
HTTPS_PROXY=http://proxy.example.com:port
no_proxy=localhost,127.0.0.1,::1
NO_PROXY=localhost,127.0.0.1,::1
EOF
. /etc/environment
```

Once proxy variables are exported into console, automatic installation will use them and propagate them to installed packages.

## Installing Edge Pack Components

Edge Pack provides the platform-level services (EP-IPU, EP-Manageability, and EP-TSN) that the
blueprint runs on. Pass `--edgepack` when installing the blueprint to install them first:

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/release-2026.3.0/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install mission_sensing_service_blueprint --edgepack
```

After the first run, the installer saves itself as `~/.local/bin/openedge-cli`. Open a new shell (or add
`~/.local/bin` to `PATH`) and call `openedge-cli` directly for the remaining steps.

During installation, the system might reboot. After it is back online, follow the instructions from
the installer to resume the installation. If the system did not reboot or the installation is done
after the reboot, continue with the application installation.

## Application Installation

```bash
openedge-cli install deterministic_threat_detection
```

If `openedge-cli` is not yet installed, run the installer directly from the script instead:

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/release-2026.3.0/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install deterministic_threat_detection
```

To install the whole profile (blueprint and application) in one step:

```bash
openedge-cli install federal_and_aerospace_ai_suite_mission_sensing_service
```

The installer places the application in
`$HOME/.local/open-edge-platform/federal-and-aerospace-ai-suite/deterministic-threat-detection`.
Go to that directory and follow [Get Started](../deterministic-threat-detection/get-started.md)
to prepare the machines and the switch, and to start and stop the application:

```bash
cd $HOME/.local/open-edge-platform/federal-and-aerospace-ai-suite/deterministic-threat-detection
```

## Removing Components

If no longer needed, you can remove a profile or a component. This does not remove dependency
items such as GPU/NPU drivers installed by `--edgepack`. To force removing everything pass
`--remove-all`. Here is an example of removing the application:

```bash
openedge-cli remove deterministic_threat_detection
openedge-cli remove deterministic_threat_detection --remove-all
```

## Related Guides

- [OEP CLI Installer guide](https://docs.openedgeplatform.intel.com/2026.3/OEP-articles/oep-cli-installer/index.html) — full installer documentation.
- [OEP CLI Installer README](https://github.com/open-edge-platform/edge-ai-libraries/blob/release-2026.3.0/frameworks/oep-installer-cli/README.md) — full command reference, options, and credentials handling.
- [First Time Setup](../deterministic-threat-detection/get-started/first-time-setup.md) — host, TSN and switch preparation.
