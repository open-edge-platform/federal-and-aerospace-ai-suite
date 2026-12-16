<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# UAV Vision Analytics

UAV Vision Analytics runs on the UAV host and needs the drivers and runtimes for Intel® GPU and
NPU acceleration. There are 2 ways to prepare that host:

1. **Edge Pack on Ubuntu** — on an existing Ubuntu 24.04 system, install the Edge Pack and
   UAV Vision Analytics with the OEP CLI Installer. See
   [Installation on Ubuntu](./uav-vision-analytics/installation-on-ubuntu.md).
2. **Customized image** — build a customized Ubuntu ISO with the Image Composer Tool,
   write it to a bootable USB, and install it on the target. See
   [Customized Image](./uav-vision-analytics/customized-image.md).

Before you start, check the [System Requirements](./uav-vision-analytics/system-requirements.md).

For the hardware and software features the provisioned platform provides, see
[Infrastructure Capabilities](./platform-capabilities.md). For common
problems, see the [Troubleshooting guide](./troubleshooting.md).

<!--hide_directive
:::{toctree}
:hidden:

System Requirements <./uav-vision-analytics/system-requirements.md>
Installation on Ubuntu <./uav-vision-analytics/installation-on-ubuntu.md>
Customized Image <./uav-vision-analytics/customized-image.md>

:::
hide_directive-->
