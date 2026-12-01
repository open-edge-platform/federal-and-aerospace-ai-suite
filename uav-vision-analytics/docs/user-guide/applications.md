# Reference Applications

Reference applications run on top of the Edge Node Infrastructure software platform, which
provides the drivers and runtimes for Intel® GPU and NPU acceleration. Set up the platform
first, as described in [Infrastructure Setup](./infrastructure-setup.md), and then deploy
one or more of the following applications:

- [UAV Vision Analytics](./uav-vision-analytics/index.md) — runs AI object detection on UAV
  camera video and outputs an RTSP stream annotated with MAVLink telemetry. It supports
  Standalone and UAV Mission Compute SDK deployment modes.
- [UAV Ground Station](./uav-ground-station/index.md) — a browser dashboard that shows the live
  video, scene captions, and host utilization of one or more UAV Vision Analytics hosts. To
  install it, see
  [Installation of the UAV Ground Station on Ubuntu](./uav-ground-station/installation-on-ubuntu.md).

<!--hide_directive
:::{toctree}
:hidden:

UAV Vision Analytics Application <./uav-vision-analytics/index.md>
UAV Ground Station Application <./uav-ground-station/index.md>

:::
hide_directive-->
