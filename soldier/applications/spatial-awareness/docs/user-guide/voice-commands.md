<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Voice commands

Hands-free control for Scenescape Handheld. Spoken audio is
transcribed with on-device OpenVINO Whisper and matched
against the phrases below.

## How to talk to the app

Tap the **VOICE** button on the right rail to start a listen session; tap again to stop.

Unknown speech is shown in the status bar as “not recognized” and does nothing.

## Localization and mapping

These four session phrases are the only localization/mapping commands.

| Say                  | Action                                                                                             |
| -------------------- | -------------------------------------------------------------------------------------------------- |
| `start localization` | Start SLAM with mapping off. If SLAM is already running, switch to localize-only.                  |
| `stop localization`  | Stop SLAM.                                                                                         |
| `start mapping`      | Start SLAM with mapping on. If already localizing, enable mapping without restarting.              |
| `stop mapping`       | Save the map locally, then stop SLAM. Does not stay in localization. No-op if SLAM is not running. |

## Camera and detection

| Say             | Aliases                               | Action                    |
| --------------- | ------------------------------------- | ------------------------- |
| `show camera`   | `camera on`, `show preview`           | Show the live camera feed |
| `hide camera`   | `camera off`                          | Hide the camera feed      |
| `detection on`  | `enable detection`, `start detection` | Enable object detection   |
| `detection off` | `disable detection`, `stop detection` | Disable object detection  |

## Panels

| Say             | Aliases                         | Action                    |
| --------------- | ------------------------------- | ------------------------- |
| `open log`      | `show log`                      | Open the log panel        |
| `open settings` | `show settings`, `app settings` | Open Device Configuration |
| `close panel`   | `go back`, `back`               | Close the side panel      |

## Map data

| Say            | Aliases                                                              | Action                                                                                                                                                                |
| -------------- | -------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `save map`     | `save locally`                                                       | Save the map locally                                                                                                                                                  |
| `upload map`   | `send map`, `publish map`                                            | Upload the saved map to Scenescape                                                                                                                                    |
| `recall map`   | `download map`                                                       | Download the scene map to the handheld                                                                                                                                |
| `clear map`    | `delete map`                                                         | Clear the local map (then `confirm` or `cancel`)                                                                                                                      |
| `link scene`   | `link to scene`                                                      | Open the Link to Scene dialog                                                                                                                                         |
| `process scan` | `build model`, `build scene`, `reconstruct scene`, `reconstruct map` | Start conditional server reconstruction; requires available mapping service, linked scene, at least two keyframes, and stopped SLAM; result is a candidate for review |

## View overlays

| Say           | Aliases                               | Action                                |
| ------------- | ------------------------------------- | ------------------------------------- |
| `recenter`    | `recenter view`, `recenter on device` | Recenter the orbit view on the device |
| `show mesh`   |                                       | Show the baseline mesh                |
| `hide mesh`   |                                       | Hide the baseline mesh                |
| `show points` |                                       | Show the point cloud                  |
| `hide points` |                                       | Hide the point cloud                  |
| `show grid`   |                                       | Show grid and origin axes             |
| `hide grid`   |                                       | Hide grid and origin axes             |
| `show boxes`  | `show detections`                     | Show detection overlay boxes          |
| `hide boxes`  | `hide detections`                     | Hide detection overlay boxes          |

## App

| Say                | Aliases                | Action                           |
| ------------------ | ---------------------- | -------------------------------- |
| `fullscreen`       |                        | Toggle fullscreen                |
| `enter fullscreen` |                        | Enter fullscreen                 |
| `exit fullscreen`  | `windowed`             | Leave fullscreen                 |
| `stop listening`   | `voice off`, `mic off` | Turn off the rail listen session |

## Confirm dialog

| Say       | Aliases     | Action                     |
| --------- | ----------- | -------------------------- |
| `confirm` | `yes`, `ok` | Accept the confirm dialog  |
| `cancel`  | `no`        | Dismiss the confirm dialog |

Implementation: [phrase matcher](../../handheld/voice/phrases.py),
[dispatch reducer](../../web/static/js/voice_dispatch.js), and
[session UI dispatch](../../web/static/js/app.js).
