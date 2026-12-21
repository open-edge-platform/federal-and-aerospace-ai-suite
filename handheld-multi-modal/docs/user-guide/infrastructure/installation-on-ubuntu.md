# Installation on Ubuntu

This guide installs the Handheld (Soldier System) Blueprint on an Ubuntu 24.04 target using
the [Open Edge Platform (OEP) CLI Installer](https://docs.openedgeplatform.intel.com/2026.3/OEP-articles/oep-cli-installer/index.html)
(`openedge-cli`). It is a single self-contained shell script that installs the Intel Edge Pack
components and the Federal and Aerospace Handheld (Soldier System) Blueprint without the need
for manual OS image build.

For the image-build and bootable-USB provisioning path instead, see
[Customized Image](./customized-image.md).

For more detailed information on Edge Pack, and its support for different Ubuntu versions
and hardware requirements, refer to
[Edge Pack documentation](https://docs.openedgeplatform.intel.com/2026.3/platform-software/edge-pack/index.html).

## Prerequisites

- Ubuntu 24.04 LTS target with Internet access (or a [configured proxy](#proxy-configuration-optional) configured as described below).
- Curl installed (your distribution may come without it).
- Sudo access on the target. The installer prompts for the sudo password unless
  `SUDO_PASSWORD` or `SUDO_ASKPASS` is set, or passwordless sudo is granted.

See the [system requirements](./system-requirements.md) for details and the hardware requirements.

### Proxy configuration (Optional)

If the system needs a proxy to download packages, configure a system-wide proxy:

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

Once proxy variables are exported into console, automatic installation will use them and propagate them to the installed packages.

## Installing Edge Pack Components

An Edge Pack provides the platform-level services (EP-IPU, EP-Manageability, and EP-TSN) that the
suite blueprint runs on. Pass `--edgepack` when installing the blueprint to install them first:

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/release-2026.3.0/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install handheld_blueprint --edgepack
```

After the first run, the installer saves itself as `~/.local/bin/openedge-cli`. Open a new shell (or add
`~/.local/bin` to `PATH`) and call `openedge-cli` directly for the remaining steps.

During installation, the system might reboot. After it is back online, follow instructions from the installer to resume installation. If the system did not reboot or installation is done after reboot, go to [Application Installation](../multi-modal/install-multimodal.md).

## Removing Edge Pack Components

If no longer needed, you can remove a profile or a component. This does not remove dependency
items such as GPU/NPU drivers installed by `--edgepack`. To force removing everything pass
`--remove-all`. Here is an example of removing a component:

```bash
openedge-cli remove federal_and_aerospace_ai_suite_handheld
openedge-cli remove federal_and_aerospace_ai_suite_handheld --remove-all
```

## Related Guides

- [OEP CLI Installer README](https://github.com/open-edge-platform/edge-ai-libraries/blob/release-2026.3.0/frameworks/oep-installer-cli/README.md) — full command reference, options, and credentials handling.
- [Customized Image](./customized-image.md) — OS image build and bootable-USB provisioning path.
- [Troubleshooting](./troubleshooting.md) — common issues and fixes.
