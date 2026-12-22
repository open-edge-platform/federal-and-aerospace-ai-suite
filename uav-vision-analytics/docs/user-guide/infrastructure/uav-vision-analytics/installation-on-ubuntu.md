<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Installation on Ubuntu

This guide installs the UAV Vision Analytics application on an Ubuntu 24.04 target using the
[Open Edge Platform (OEP) CLI Installer](https://docs.openedgeplatform.intel.com/dev/OEP-articles/oep-cli-installer/index.html)
(`openedge-cli`), without the need for a manual OS image build. It is a single self-contained shell
script that installs the required system packages, downloads the application, fetches the models,
and builds the images. It deploys the
[Standalone Mode (Pymavlink)](../../uav-vision-analytics/deploy/deploy-standalone.md) stack, which runs PX4 SITL and
simulated cameras on the same host.

For the manual path instead, see [Install UAV Vision Analytics Application](../../uav-vision-analytics/install-uav-app.md).
To build a customized OS image first, see [Customized Image](./customized-image.md).
For the hardware and software requirements, see [System Requirements](./system-requirements.md).

For more detailed information on Edge Pack, and its support for different Ubuntu versions
and hardware requirements, refer to the
[Edge Pack documentation](https://docs.openedgeplatform.intel.com/dev/platform-software/edge-pack/index.html).

## Prerequisites

- Ubuntu 24.04 LTS target with Internet access (or a [configured proxy](#proxy-configuration-optional)).
- Sudo access on the target. The installer prompts for the sudo password unless `SUDO_PASSWORD` or
  `SUDO_ASKPASS` is set, or passwordless sudo is granted.
- An Intel GPU and NPU for the default camera configuration (NPU object detection, GPU captioning).
  See the [camera configuration](../../uav-vision-analytics/how-to-customize/camera-management/configure-cameras.md) to change devices.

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

## Step 1: (Optional) Install the Edge Pack Components

Edge Pack provides platform-level services (EP-IPU, EP-Manageability, and EP-TSN). Install the UAV
blueprint with `--edgepack` to add them:

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/release-2026.3.0/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install uncrewed_aerial_vehicle_blueprint --edgepack
```

During installation the system might reboot. After it is back online, follow the instructions from
the installer to resume. If the system did not reboot, go to the next step.

## Step 2: Install UAV Vision Analytics

```bash
curl -fsSL https://raw.githubusercontent.com/open-edge-platform/edge-ai-libraries/refs/heads/release-2026.3.0/frameworks/oep-installer-cli/rendered/openedge-cli-federal-aerospace | bash -s -- install uncrewed_aerial_vehicle_vision_analytics
```

The installer might require your input up to twice. Watch the terminal and respond when prompted; otherwise, the installation pauses until you provide the required input. Licenses you accepted before are skipped, and the sudo prompt does not
appear if sudo needs no password:

1. **Accept the model licenses.** A full-screen license screen lists the InternVL2-1B and YOLO11s
   model licenses.
   1. Read both licenses. Press `Tab` to switch between the list and the text pane, and use the
      arrow keys or `PgUp`/`PgDn` to scroll to the end of each license.
   2. When the status line shows `all 2 read`, press `Shift+A` (capital `A`; lowercase `a` is ignored)
      to accept all licenses. Alternatively press `Tab` until the **Accept all 2 licenses** button is
      highlighted and press `Enter`. Press `q` and then `y` to decline and exit; the installation does
      not continue.
   3. On the **Confirm acceptance** screen, type `accept` and press `Enter`. Press `Esc` to go back.
2. **Enter the sudo password.** The prompt `[sudo] password for <user>:` appears at the bottom of
   the *Installation progress* screen, while the step list (for example `system_inspection`) shows
   `installing`. The text you type is not echoed. Enter the password and press `Enter`. To avoid
   the prompt, set `SUDO_PASSWORD` or `SUDO_ASKPASS`, or use passwordless sudo, see
   [Prerequisites](#prerequisites).

The installer:

- installs Docker, Git, Make, and the GPU and NPU runtime packages if missing;
- clones the `release-2026.3.0` source into
  `~/.local/open-edge-platform/uav-mission-compute-sdk/vision-analytics/uav-vision-analytics`;
- generates `.env` and sets `HOST_IP` to the detected address of the machine;
- downloads the YOLO11s detection model and the InternVL2-1B captioning model;
- pulls and builds the container images.

> [!NOTE]
> This step downloads and converts models, so it takes a while.

The step succeeds when the installer ends with the `Installation completed` banner and no
component is marked `failed`. If a component fails, the banner shows the failed count and the last
lines of its log, and the log path (`~/.local/open-edge-platform/openedge-cli/<date>.logs`); see
[Troubleshooting](#troubleshooting).

After the first run, the installer saves itself as `~/.local/bin/openedge-cli`. Open a new shell (or add
`~/.local/bin` to `PATH`) and call `openedge-cli` directly for the remaining steps.

Check that the application and the models are in place:

```bash
ls ~/.local/open-edge-platform/uav-mission-compute-sdk/vision-analytics/uav-vision-analytics/resources/models/yolo11s/yolo11s_openvino_model/
docker images | grep -E 'uav-vision-analytics|dlstreamer-pipeline-server'
```

The first command lists `yolo11s.xml` and `yolo11s.bin`. The second lists the
`uav-vision-analytics-mavlink-router` and `dlstreamer-pipeline-server` images.
Then continue with [Step 3](#step-3-start-the-application).

### Install ffmpeg

The installer does not install `ffmpeg`. It provides `ffplay` for viewing the RTSP streams and `ffmpeg`
for recording them, see [System Requirements](./system-requirements.md#software-requirements). Install it with:

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
```

### (Optional) Install the whole UAV profile

The command in this step installs UAV Vision Analytics only. Run the following command **in addition**
only if you also want the UAV blueprint and the ground station on this machine. The profile includes
vision analytics, so skip it if you only need vision analytics. You do not need it for the next steps.

```bash
openedge-cli install federal_and_aerospace_ai_suite_uncrewed_aerial_vehicle
```

## Step 3: Start the Application

Profiles cannot be started as a group; start the individual component:

```bash
openedge-cli start uncrewed_aerial_vehicle_vision_analytics
```

The command starts the standalone stack, waits until the services are healthy, and starts the
cameras immediately. You do not need to arm the vehicle. The step succeeds when the command returns
to the prompt without an error; then continue with Step 4 to confirm that the cameras are running.

## Step 4: Verify the Streams

```bash
cd ~/.local/open-edge-platform/uav-mission-compute-sdk/vision-analytics/uav-vision-analytics
make cameras-status
```

The output looks like this. All three cameras should report `RUNNING` at about 30 fps:

```text
camera          asked for (file)              running                       state     fps   matches
front_camera    uav_object_detection_npu_gpu  uav_object_detection_npu_gpu  RUNNING   30.3  yes
bottom_camera   uav_object_detection_npu_gpu  uav_object_detection_npu_gpu  RUNNING   30.0  yes
back_camera     uav_object_detection_npu      uav_object_detection_npu      RUNNING   30.3  yes
```

The annotated streams are published at:

```text
rtsp://<HOST_IP>:8555/uav-front-camera
rtsp://<HOST_IP>:8555/uav-bottom-camera
rtsp://<HOST_IP>:8555/uav-back-camera
```

Continue with [How-To Guides](../../uav-vision-analytics/how-to-guides.md) to view them, connect QGroundControl, or add the ground station.

## Stop the Application

```bash
openedge-cli stop uncrewed_aerial_vehicle_vision_analytics
```

## Troubleshooting

The installer prints the last lines of the failing component and the path of the full log
(`~/.local/open-edge-platform/openedge-cli/<date>.logs`).

### The installer seems stuck

A prompt at the bottom of the screen is waiting for input: the `[sudo] password` prompt, or the
license screens. See [Step 2](#step-2-install-uav-vision-analytics).

### The installer stops with `Port 1883 is occupied`

Another stack, for example the UAV Mission Compute SDK `mqtt-broker`, already uses port 1883, so the
installer ends with `@@FAIL` after a few seconds. Stop that stack (`docker ps` shows which container
publishes the port) and run the installer again.

### The installer stops with `Refusing to overwrite a different repository or tracked local changes`

Each install updates the application source in
`~/.local/open-edge-platform/uav-mission-compute-sdk/vision-analytics` with `git`. It refuses when a
tracked file there was edited, for example `configs/cameras-pymavlink.yaml`. It also stops with
`Stop uncrewed_aerial_vehicle_vision_analytics before updating its source.` while the stack is
running. Stop the stack, revert or stash the edits, and run the installer again:

```bash
openedge-cli stop uncrewed_aerial_vehicle_vision_analytics
cd ~/.local/open-edge-platform/uav-mission-compute-sdk/vision-analytics
git status --short --untracked-files=no
git stash
```

Untracked files such as `.env` do not block the installer. Save a copy of your edits first if you
want to keep them, because the installer checks out the release source again.

### Downloads fail behind a proxy

See [Proxy configuration](#proxy-configuration-optional) and
[Troubleshooting UAV Blueprint](../../uav-vision-analytics/troubleshooting.md).

### The installer download fails with `HTTP 504`

A proxy can answer `504 Gateway Timeout` for GitHub for a while. The command then ends at once with
`curl: (22) The requested URL returned error: 504`. Run the same command again until the download
succeeds. Failures while the installer downloads the models are retried automatically.

## Removing Components

Remove the application and its workspace. This does not remove dependencies such as the GPU and NPU
drivers or Docker; pass `--remove-all` to force removing everything:

```bash
openedge-cli remove uncrewed_aerial_vehicle_vision_analytics
```

## Related Guides

- [OEP CLI Installer README](https://github.com/open-edge-platform/edge-ai-libraries/blob/main/frameworks/oep-installer-cli/README.md): full command reference, options, and credentials handling.
- [Install UAV Vision Analytics Application](../../uav-vision-analytics/install-uav-app.md): manual deployment of the Standalone and UAV Mission Compute SDK modes.
- [Customized Image](./customized-image.md): build a customized Ubuntu image and install it from a bootable USB stick.
- [System Requirements](./system-requirements.md): hardware and software requirements.
- [Benchmarks](../../benchmark.md): performance tests for the platform.
