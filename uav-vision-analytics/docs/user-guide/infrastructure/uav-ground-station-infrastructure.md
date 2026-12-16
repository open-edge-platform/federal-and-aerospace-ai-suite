<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# UAV Ground Station

The UAV Ground Station is a browser dashboard that runs on a machine separate from the UAV host,
for example a ground-station laptop. There are 2 ways to prepare that machine:

1. **Ubuntu with the OEP CLI Installer** — on an existing Ubuntu 24.04 system, install the
   UAV Ground Station with the OEP CLI Installer. See
   [Installation on Ubuntu](./uav-ground-station/installation-on-ubuntu.md).
2. **Customized image** — build a customized Ubuntu ISO with the Image Composer Tool,
   write it to a bootable USB, and install it on the target. See
   [Customized Image](./uav-ground-station/customized-image.md).

Before you start, check the [System Requirements](./uav-ground-station/system-requirements.md).

For the features of a machine provisioned with the Infrastructure software, see
[Infrastructure Capabilities](./platform-capabilities.md). For common
problems, see the [Troubleshooting guide](./troubleshooting.md).

<!--hide_directive
:::{toctree}
:hidden:

System Requirements <./uav-ground-station/system-requirements.md>
Installation on Ubuntu <./uav-ground-station/installation-on-ubuntu.md>
Customized Image <./uav-ground-station/customized-image.md>

:::
hide_directive-->
