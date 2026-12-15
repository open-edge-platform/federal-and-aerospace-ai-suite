# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""!
@file slam.launch.py
@brief ROS 2 launch file — RTAB-Map SLAM only (camera launched separately).

Assumes the realsense2_camera driver is already running (started by the app via
camera.launch.py).  Launches only the odometry and SLAM nodes so that the
camera driver is never duplicated.

Key output topics (consumed by the handheld app):
  /rtabmap/mapData     — rtabmap_msgs/MapData  (point cloud + graph)
  /rtabmap/odom        — nav_msgs/Odometry     (6-DOF pose)
"""

import os
from pathlib import Path

from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node

from launch import LaunchDescription


def generate_launch_description():
    load_db = LaunchConfiguration("load_db")
    viz = LaunchConfiguration("viz")

    # ── Camera topics (realsense2_camera publishes under /camera/camera/ namespace) ─
    # Shared by icp_odometry, cloud converter, and the rtabmap SLAM node
    depth_remappings = [
        ("rgb/image", "/camera/camera/color/image_raw"),
        ("rgb/camera_info", "/camera/camera/color/camera_info"),
        ("depth/image", "/camera/camera/aligned_depth_to_color/image_raw"),
    ]

    # Persistent RTAB-Map database — the resume artifact for other Linux
    # handhelds. The app sets SCENESCAPE_RTABMAP_DB to the active scene's
    # maps/<id>/rtabmap.db, which is the file the mapping bundle uploads.
    # A manual `ros2 launch` with the variable unset keeps the legacy path.
    #
    # Fresh mapping passes -d (delete + start clean).  Resuming a saved map
    # loads this DB and does NOT pass -d.  rtabmap only writes the map here on
    # a CLEAN shutdown (SIGINT), so the app's SLAM stop path must terminate the
    # node gracefully or the saved map will be empty and relocalization will
    # silently fail on the next launch.
    _DB_PATH = os.environ.get("SCENESCAPE_RTABMAP_DB", "").strip() or str(
        Path("~/.local/share/scenescape-handheld/rtabmap.db").expanduser()
    )
    Path(_DB_PATH).parent.mkdir(parents=True, exist_ok=True)

    # Depth cutoff from Device settings (handheld.map_manager.config.DEPTH_MAX_M).
    # The app exports it so loop-closure features and cloud assembly drop the
    # same far-field noise.
    try:
        _MAX_DEPTH_M = float(os.environ.get("SCENESCAPE_MAX_DEPTH_M", "") or 3.0)
    except ValueError:
        _MAX_DEPTH_M = 3.0
    if not (0.5 <= _MAX_DEPTH_M <= 10.0):
        _MAX_DEPTH_M = 3.0

    slam_params = [
        {
            "frame_id": "camera_link",
            "subscribe_depth": True,
            # subscribe_odom_info=False: rtabmap syncs only 4 topics (rgb, camera_info,
            # depth, odom).  With True, a 5th topic (odom_info) must be included in the
            # approx_sync window; in practice the sync fails silently — rtabmap drops
            # every frame, publishes no /global_pose and no /cloud_map.
            # Viewer keeps the last cloud visible regardless of localization state.
            "subscribe_odom_info": False,
            "approx_sync": True,
            "publish_tf": True,
            "qos": 1,
            # Reduce memory pressure on the handheld
            "Mem/STMSize": "30",
            # Persistent database so the full map survives app restarts
            "database_path": _DB_PATH,
            # Publish cloud_map on every new keyframe (not only on loop closure)
            "map_always_update": True,
            # Map/keyframe update rate (Hz).  RTAB-Map DEFAULTS TO 1 Hz, which caps
            # keyframe creation — and therefore how fast new /cloud_map points appear —
            # at one per second.  Sweeping the camera across fresh area faster than that
            # makes new "swaths" of geometry trail the view by up to ~1 s per keyframe
            # (the "new points show up after a delay" symptom).  2 Hz halves that lag so
            # new surfaces materialise as you scan, at a modest extra loop-closure /
            # graph cost per second (well within headroom on this machine).  The
            # accuracy gates (Vis/MinInliers, RGBD/OptimizeMaxError) are unchanged, so
            # faster detection does not relax loop-closure correctness.
            "Rtabmap/DetectionRate": "2.0",
            # Cap on one map update.  0 disables the cap: the update always finishes.
            # A non-zero cap (0.7 ms was tried) skips overrunning updates, which left
            # gaps in the live cloud and generated mesh while mapping.
            "Rtabmap/TimeThr": "0",
            # Loop closure: use ORB features (always available; SURF requires nonfree OpenCV)
            "Kp/DetectorStrategy": "2",  # ORB
            "RGBD/LoopClosureEnabled": "true",
            # Loop closure feature budget — higher than odometry because loop closure
            # only runs at keyframe rate (not 30 Hz), so the extra extraction cost is
            # amortised over far more frames.  More features → more inlier candidates
            # → better initial visual alignment before ICP takes over.
            "Vis/MaxFeatures": "1000",
            # Visual pre-alignment inlier floor for loop closure.  This is intentionally
            # LOWER than the odometry node's Vis/MinInliers (50) because the two tasks
            # have fundamentally different geometry:
            #   • Odometry (F2M): current frame vs a rolling local visual submap built
            #     from nearby recent frames — very similar viewpoint, easy to get 50+.
            #   • Loop closure (cold-start reloc): current view vs a SINGLE stored
            #     keyframe from an arbitrary earlier pose — partial overlap, different
            #     distance, rotated viewpoint.  Demanding 50 inliers here kills recall
            #     and makes relocalization appear random.
            # ICP (Reg/Strategy=2) is the true accuracy gate: it requires overlapping
            # depth geometry to converge and rejects wrong visual matches reliably.
            # RGBD/OptimizeMaxError=1.5 is the final graph-error gate.  A false visual
            # match that somehow passes 20-inlier PnP AND ICP AND graph optimization is
            # effectively impossible indoors.
            # Lowered 20 → 15: offline rtabmap-reprocess analysis of the saved map
            # showed several correct loop closures landing at 11–13 visual inliers
            # (matches=54), just under 20.  15 recovers them while staying well above
            # the false-match floor (graph-optimization error gating catches any that
            # slip through).
            "Vis/MinInliers": "15",
            # PnP reprojection-error threshold for loop-closure inlier classification.
            # DEFAULT IS 2 PIXELS — too tight: D455 depth noise at 2 m (~10–15 mm)
            # projects to 3–4 px even for geometrically-correct matches, so 2 px gives
            # 0 inliers and no loop closure ever fires.
            #
            # 4 px is the accuracy/recall sweet spot found by offline rtabmap-reprocess
            # on the real map: it ABSORBS true D455 depth noise (~2–3 px out to ~2 m)
            # while REJECTING the sloppy 4–8 px matches that made localization
            # "slightly off".  4 px gave the highest loop-closure recall in the sweep
            # (35 vs 34 at 8 px, 28 at 3 px) AND tighter poses.  Since ICP is disabled
            # (Reg/Strategy=0 — it rejects 100 % of closures on these planar RGB-D
            # scans), this reprojection gate is the primary pose-accuracy control.
            "Vis/PnPReprojError": "4.0",
            # Iteratively re-solve the PnP pose using all classified inliers (default 0
            # = no refinement).  5 iterations measurably tightens each accepted
            # loop-closure pose with no recall cost — the main sub-centimetre refinement
            # now that ICP is off.
            "Vis/PnPRefineIterations": "5",
            # Vis/FeatureType defaults to -1 (= Kp/DetectorStrategy) so ORB is already
            # used for loop closure verification — no override needed.
            #
            # ── Registration strategy: VISUAL ONLY (was visual+ICP) ───────────────────
            # CRITICAL: Reg/Strategy=2 (visual+ICP) was REJECTING 100 % OF LOOP CLOSURES.
            # Proven by offline rtabmap-reprocess on the saved map:
            #   Reg/Strategy=0 (visual)     → 12–16 loop closures detected
            #   Reg/Strategy=2 (visual+ICP) →  0 loop closures (every one rejected)
            # ICP point-to-plane fails on handheld RGB-D indoor scans because flat walls
            # are geometrically low-complexity and partially-overlapping depth clouds
            # give too few correspondences — so the ICP refinement step silently rejects
            # the (otherwise correct) visual alignment, and it also kills every proximity
            # detection (proximity registration runs through the same pipeline).
            # Depth-lifted PnP (Vis/EstimationType=1) already yields metric-scale
            # alignment for loop-closure registration.
            "Reg/Strategy": "0",  # visual only — ICP rejects everything here
            # Icp/* parameters below are retained but INERT while Reg/Strategy=0.  Kept
            # so re-enabling ICP for experiments doesn't require re-deriving them.
            "Icp/VoxelSize": "0.05",
            "Icp/MaxCorrespondenceDistance": "0.1",
            "Icp/PointToPlane": "true",
            "Icp/Iterations": "30",
            # Bundle adjustment: run gtsam BA on loop closure
            "Optimizer/Strategy": "1",  # GTSAM
            "RGBD/OptimizeFromGraphEnd": "false",
            # Graph-error ceiling for loop closure rejection.  1.0 m was fine for short
            # walks but can reject a valid ICP-refined closure if drift compounded over
            # a long path.  1.5 m gives GTSAM room to absorb moderate accumulated error
            # while still catching wild mis-relocalisations.
            "RGBD/OptimizeMaxError": "1.5",
            # Bayesian loop-closure acceptance threshold (RTAB-Map default 0.11).  The
            # real accuracy gates after a candidate passes this are the visual inlier
            # count (Vis/MinInliers) and the graph-optimization error ceiling
            # (RGBD/OptimizeMaxError) — both confirmed by reprocess to reject the 52°
            # wrong matches while accepting correct ones.
            "Rtabmap/LoopThr": "0.11",
            # Ignore depth beyond the configured cutoff for feature tracking.  D455
            # noise at 3 m is ~20–30 mm; beyond that, 3D feature positions are too
            # noisy for reliable PnP pose estimation.  Follows config.DEPTH_MAX_M.
            "Kp/MaxDepth": f"{_MAX_DEPTH_M:.3f}",
            # Same cutoff for the 3D features loop-closure PnP is solved on.
            "Vis/MaxDepth": f"{_MAX_DEPTH_M:.3f}",
            # Cloud assembly: include depth points up to the same cutoff so
            # /cloud_map does not retain far-field ghost points.
            "cloud_max_depth": _MAX_DEPTH_M,
            # Sample every other depth pixel (320×240) instead of the default
            # every 4th (160×120). More input observations per keyframe gives
            # the voxel filter more votes to average, producing crisper surfaces.
            "cloud_decimation": 2,
            # Merge all depth observations within each 2 cm voxel into one point.
            # D455 depth noise at 1 m is ~3–5 mm, well under the 2 cm voxel —
            # repeated observations of the same surface collapse to a single thin
            # shell rather than a ~2 cm thick fuzzy mass.
            "cloud_voxel_size": 0.02,
            # Minimum depth for point cloud assembly.
            "cloud_min_depth": 0.3,
            # Noise / outlier filter: remove points with fewer than
            # cloud_noise_filtering_min_neighbors neighbours within
            # cloud_noise_filtering_radius metres.  Flying pixels that survive
            # the camera-level spatial filter are isolated in 3D; real surface
            # points always have dense neighbours after voxelisation.
            # Tightened from 0.10 m to 0.05 m: any point that has no neighbour
            # within 5 cm is isolated noise — genuine surfaces at the 2 cm voxel
            # size always produce dense clusters well within this radius.
            "cloud_noise_filtering_radius": 0.05,
            "cloud_noise_filtering_min_neighbors": 5,
        }
    ]

    # Parameters applied whenever a saved rtabmap.db is loaded — for BOTH
    # continue-mapping and localization-only resume.
    #
    # CRITICAL — Two-phase startup for cold-start relocalization:
    # ─────────────────────────────────────────────────────────────
    # Setting Mem/IncrementalMemory=false (localization mode) and
    # Mem/InitWMWithAllNodes=true AT THE SAME TIME causes RTAB-Map to skip WM
    # population.  The localization-mode init path sees no incremental memory and
    # skips the DB→WM transfer, leaving WM empty (wm_size=0) and making loop
    # closure impossible.
    #
    # RTAB-Map runs ONLY in mapping mode (Mem/IncrementalMemory=true).  When a
    # saved DB exists, reload_db_params loads the stored map into Working Memory
    # so loop closure and proximity detection can relocalize against it.
    #
    # NOTE: set_mode_localization service is NEVER called because it clears the
    # in-memory vocabulary dictionary, causing rtabmap to write an empty Word table
    # on shutdown.  The next DB load then fails (loadWordsQuery mismatch → SIGABRT).
    # Geometry integration is controlled by the Python map manager's mapping_enabled
    # flag instead, providing the same UX without destroying the vocabulary.
    reload_db_params = {
        "Mem/InitWMWithAllNodes": "true",
        # Proximity detection MUST stay enabled (RTAB-Map default true).  Offline
        # rtabmap-reprocess on the saved map proved proximity is the PRIMARY
        # localization mechanism — 12–14 of every ~15 localizations were proximity
        # detections, only 1–3 were appearance-based global loop closures.  The
        # previous "RGBD/ProximityBySpace=false" override (added to avoid a wrong
        # cold-start match near the map origin) silently removed the bulk of all
        # localization ability.  The cold-start wrong-origin risk is instead handled
        # by RGBD/OptimizeMaxError, which reprocess confirmed rejects the ~52° wrong
        # matches while accepting correct ones.  (Leaving this at the default by NOT
        # overriding it.)
        #
        # BoW threshold for the cold-start global search.  0.07 (vs default 0.11) is
        # a mild relaxation that improves recall of weak-but-correct appearance
        # matches without the false-positive flood that 0.03 produced in testing.
        "Rtabmap/LoopThr": "0.07",
    }

    # ── Visual odometry ────────────────────────────────────────────────────────
    # rgbd_odometry tracks ORB features on the RGB image and lifts them to 3D
    # using the aligned depth image (purely visual, no IMU).
    #
    # IMU was removed because:
    # 1. IMU dead-reckoning kept odom_info.lost = false even when the camera was
    #    physically blocked, preventing the "lost" state from firing.
    # 2. Between rtabmap keyframes, the IMU-based pose update added noise to
    #    /global_pose, making the trajectory path visually useless.
    # Pure visual F2M odometry fails immediately when features disappear (camera
    # covered → odom_info.lost = true within one frame) and produces a clean,
    # feature-driven trajectory with no inertial drift between keyframes.
    #
    # The separate point_cloud_xyzrgb node is no longer needed: rgbd_odometry
    # subscribes to the depth image directly, and the rtabmap SLAM node builds
    # cloud_map from depth internally via subscribe_depth=True.
    vis_odom_params = [
        {
            "frame_id": "camera_link",
            "approx_sync": True,
            "publish_tf": True,
            "qos": 1,
            "subscribe_depth": True,  # depth lifts 2D feature matches to 3D
            # Visual-only: IMU caused false "tracked" state during occlusion.
            "subscribe_imu": False,
            # ORB: non-patented, fast, reliable on textured indoor surfaces.
            "Vis/FeatureType": "2",  # ORB
            # Odometry runs at the full camera frame rate (30 Hz).  1000 features was
            # taking 20–30 ms per frame — right at the frame budget — causing the queue
            # to back up and RTAB-Map to stall for 30+ seconds waiting for new keyframes.
            # 600 features provides enough candidates to reliably find 50 inliers on
            # well-textured surfaces at roughly half the extraction cost.
            "Vis/MaxFeatures": "600",
            # 50 RANSAC inliers required for odometry acceptance — same threshold used
            # for the SLAM loop-closure node below.  Frames with fewer than 50 consistent
            # 3-D correspondences are treated as lost, preventing a weak match from
            # drifting the pose before being corrected by a loop closure.
            "Vis/MinInliers": "50",
            # Features farther than the Device-settings cutoff keep no 3D position, so
            # noisy far depth cannot pull the F2M pose.  They still match in 2D.
            "Vis/MaxDepth": f"{_MAX_DEPTH_M:.3f}",
            # Frame-to-map (F2M): new frames are matched against a rolling local visual
            # map rather than just the previous frame.  One blurry or feature-poor
            # frame cannot break the chain — the local map still has enough landmarks.
            "Odom/Strategy": "0",  # F2M
            # Reset visual odometry to identity after this many consecutive rejected
            # frames.  When odometry resets it publishes a high-variance pose, which
            # makes the RTAB-Map node declare "High variance detected, triggering a new
            # map" and start a NEW, unlinked map session.  Until a cross-session loop
            # closure stitches that fragment back, new points cannot be placed in the
            # map frame — this is the cause of the "points don't show up for a long
            # time" display lag and the 5-way session fragmentation seen in the DB.
            #
            # 4 frames (~130 ms) was chosen to FORCE relocalization on cover/uncover
            # back when loop closure was broken.  A short texture loss still made
            # odometry reset, and RTAB-Map then opened a second map session.  Points
            # from that fragment stayed invisible until a later loop closure stitched
            # them in as one huge swath.  45 frames (~1.5 s) rides through brief blur /
            # fast-turn / blank-wall hiccups without resetting, while still resetting on
            # a genuine sustained occlusion (a real lens cover lasts well over a
            # second).
            "Odom/ResetCountdown": "45",
            "Odom/GuessMotion": "true",  # constant-velocity extrapolation between frames
        }
    ]

    vis_odom_node = Node(
        package="rtabmap_odom",
        executable="rgbd_odometry",
        output="screen",
        parameters=vis_odom_params,
        remappings=depth_remappings,
    )

    # Fresh mapping: do not load saved DB (-d).
    fresh_mapping = IfCondition(
        PythonExpression(
            [
                "'",
                load_db,
                "' != 'true'",
            ]
        )
    )
    # Continue mapping from saved rtabmap.db.
    continue_mapping = IfCondition(
        PythonExpression(
            [
                "'",
                load_db,
                "' == 'true'",
            ]
        )
    )

    # ── SLAM node (mapping mode, fresh start — clears in-memory map) ───────────
    slam_node = Node(
        package="rtabmap_slam",
        executable="rtabmap",
        output="screen",
        parameters=slam_params,
        remappings=depth_remappings,
        arguments=["-d"],
        condition=fresh_mapping,
    )

    # ── SLAM node (mapping mode, continue from saved rtabmap.db) ──────────────
    # reload_db_params loads the saved map into Working Memory so loop closure
    # and proximity detection can relocalize against it.
    # NOTE: set_mode_localization is NEVER called from Python because it clears
    # the in-memory vocabulary dictionary, causing rtabmap to write an empty
    # Word table on shutdown.  The next DB load then fails (loadWordsQuery
    # mismatch → SIGABRT).  RTAB-Map stays in mapping mode; geometry integration
    # is controlled by the Python map manager's mapping_enabled flag instead.
    slam_continue_node = Node(
        package="rtabmap_slam",
        executable="rtabmap",
        output="screen",
        parameters=slam_params + [reload_db_params],
        remappings=depth_remappings,
        condition=continue_mapping,
    )

    # ── Visualizer (optional) ─────────────────────────────────────────────────
    viz_node = Node(
        package="rtabmap_viz",
        executable="rtabmap_viz",
        output="screen",
        parameters=slam_params,
        remappings=depth_remappings,
        condition=IfCondition(viz),
    )

    return LaunchDescription(
        [
            DeclareLaunchArgument(
                "load_db",
                default_value="true",
                description="If true, continue from rtabmap.db instead of clearing (-d).",
            ),
            DeclareLaunchArgument(
                "viz",
                default_value="false",
                description="Launch rtabmap_viz for live 3-D map visualization.",
            ),
            vis_odom_node,
            slam_node,
            slam_continue_node,
            viz_node,
        ]
    )
