# Scenescape Handheld

Scenescape Handheld showcases moving-camera support through a Scenescape scene controller.

The handheld is the
first form factor; UGVs (uncrewed ground vehicles) and UAVs (uncrewed aerial
vehicles) motivate the wider goal of independently localized systems working in
a shared scene frame.

Current workflows include:

- Running RealSense-backed handheld mapping workflows.
- Viewing live camera and map overlays.
- Linking to an existing Scenescape scene.
- Floor calibration and AprilTag alignment of local maps to a shared scene.
- Saving and transferring meshes and SLAM map bundles.
- Publishing live camera pose and optional depth-enriched object detections.
- Voice control, status indicators, and diagnostics.

The handheld runs the client and local ROS processes. Scenescape manager,
controller, broker, and optional mapping services run on a separate edge node
(EN). Local mapping can be used without a manager connection.

## Platform and Camera Requirements

- Ubuntu 24.04 or 26.04 (fresh install supported)
- Exactly one Intel RealSense camera must be connected before launch. D455 was tested by the developers.

## Install

From application main directory:

```bash
./install.sh
```

For more details, see [installation](docs/user-guide/getting-started.md#installation).

## Launch

Start the application using the desktop launcher `Scenescape Handheld`

The application opens on a **Scenes** gallery with one scene created by default. Tap on that scene to enter its mapping session and tap start mapping.

Consult the [getting started guide](docs/user-guide/getting-started.md) for detailed instructions on using the application.

## Security considerations

- **ROS 2 is reachable from the local network.** DDS traffic is neither
  authenticated nor encrypted, so any host on the same network can read
  camera/pose topics or publish to them. Run only on a trusted, isolated network.
- **TLS certificate verification is disabled** for all Scenescape connections
  (REST and MQTT). Traffic can be intercepted or impersonated by anyone on the path to the edge node.
- **Scene credentials are stored in plain text** in
  `~/.local/share/scenescape-handheld/`, redact settings and diagnostics before sharing.

See [scenescape-integration.md](docs/developer-guide/scenescape-integration.md) for details.

## Documentation

- [Security policy](SECURITY.md): private vulnerability reporting and disclosure.
- [Getting started](docs/user-guide/getting-started.md): current operator workflow.
- [Scenescape integration](docs/developer-guide/scenescape-integration.md): REST/MQTT contracts,
  deployment boundaries, security limitations, and verification.
- [AprilTag alignment](docs/user-guide/apriltag-alignment.md): shared scene coordinates.
- [Voice commands](docs/user-guide/voice-commands.md): command availability and limitations.
- [Engineering handoff memory](docs/developer-guide/engineering-handoff-memory.md): code map,
  implementation constraints, tests, and productization analysis.
- [Map and scene architecture](docs/developer-guide/map-scene-architecture.md): current frame
  contract and floor one-shot lock.
