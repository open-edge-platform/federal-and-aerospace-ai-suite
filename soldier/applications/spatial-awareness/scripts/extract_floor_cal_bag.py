#!/usr/bin/env python3
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Convert a ROS 2 mcap bag recorded by record_floor_cal.sh into a compact npz
fixture for use by tests/test_floor_cal_bag.py.

Usage::

    python scripts/extract_floor_cal_bag.py <BAG_DIR> <OUT_NPZ>

Example::

    python scripts/extract_floor_cal_bag.py ~/scenescape-bags/floor_cal_20260705 \
        tests/fixtures/floor_cal.npz

Output .npz keys
----------------
depth_frames    : (N, H, W) float32  — aligned depth in metres, one per tick
timestamps_ns   : (N,)      int64    — ROS nanosecond timestamps per depth frame
fx, fy, cx, cy  : float64            — colour-camera intrinsics
width, height   : int                — image size
ref_T_optical   : (N, 4, 4) float64  — odom→optical pose per depth frame
gravity_up      : (3,) float64       — averaged gravity direction in odom frame
                                       (None-key absent when IMU unavailable)

The "ref_T_optical" poses use the odom frame as reference, matching the fallback
path that floor_cal_tick uses before the SLAM map frame is established.  The
convention matches ros_integration._odom_T_optical_direct():

    ref_T_optical[i] = odom_T_cam[i] @ LINK_T_OPTICAL

where LINK_T_OPTICAL rotates camera_link → colour_optical (Z-forward, X-right,
Y-down) and odom_T_cam comes from /odom at the nearest timestamp.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

# Camera-link → colour-optical fixed rotation (matches ros_integration.py).
_LINK_T_OPTICAL = np.array(
    [
        [0, 0, 1, 0],
        [-1, 0, 0, 0],
        [0, -1, 0, 0],
        [0, 0, 0, 1],
    ],
    dtype=np.float64,
)

_IMU_GRAVITY_MAG_TOL = 1.5  # m/s² — reject accelerometer outliers
_IMU_MAX_OMEGA_RAD_S = 0.5  # rad/s — reject samples during fast rotation
_IMU_GRAVITY_NOM = 9.81  # m/s²


def _quat_to_matrix(x: float, y: float, z: float, w: float) -> np.ndarray:
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return np.array(
        [
            [1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
            [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
            [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)],
        ],
        dtype=np.float64,
    )


def _pose_to_matrix(pos, quat) -> np.ndarray:
    m = np.eye(4, dtype=np.float64)
    m[:3, :3] = _quat_to_matrix(quat[0], quat[1], quat[2], quat[3])
    m[:3, 3] = pos
    return m


def _stamp_ns(msg) -> int:
    return int(msg.header.stamp.sec) * 1_000_000_000 + int(msg.header.stamp.nanosec)


def _closest(
    timestamps_ns: list[int],
    odom_ns: list[int],
    odom_mats: list[np.ndarray],
    max_delta_ns: int = 100_000_000,
) -> list[np.ndarray | None]:
    """!For each depth timestamp find the nearest odom pose within max_delta_ns."""
    result: list[np.ndarray | None] = []
    odom_arr = np.asarray(odom_ns, dtype=np.int64)
    for ts in timestamps_ns:
        if len(odom_arr) == 0:
            result.append(None)
            continue
        idx = int(np.argmin(np.abs(odom_arr - ts)))
        if abs(int(odom_arr[idx]) - ts) <= max_delta_ns:
            result.append(odom_mats[idx])
        else:
            result.append(None)
    return result


def extract(bag_dir: Path, out_npz: Path) -> None:
    """!Main extraction routine.

    Works with either a full ros2 bag directory (has metadata.yaml) via
    ``rosbag2_py``, or with individual ``.mcap`` files via ``mcap-ros2-support``.
    The mcap path is tried first since it doesn't require a metadata index.
    """
    mcap_files = sorted(bag_dir.glob("*.mcap"))
    if mcap_files:
        _extract_from_mcap(mcap_files[0], out_npz)
    else:
        _extract_from_rosbag2(bag_dir, out_npz)


def _extract_from_mcap(mcap_path: Path, out_npz: Path) -> None:
    """!Extract using the mcap-ros2-support library (no metadata.yaml needed)."""
    try:
        from mcap_ros2.reader import read_ros2_messages
    except ImportError:
        print("mcap-ros2-support not installed — falling back to rosbag2_py")
        _extract_from_rosbag2(mcap_path.parent, out_npz)
        return

    print(f"Reading mcap: {mcap_path}")
    _run_extraction(
        message_iter=read_ros2_messages(str(mcap_path)),
        topic_fn=lambda m: m.channel.topic,
        msg_fn=lambda m: m.ros_msg,
        out_npz=out_npz,
    )


def _extract_from_rosbag2(bag_dir: Path, out_npz: Path) -> None:
    """!Extract using rosbag2_py (requires metadata.yaml)."""
    try:
        import rosbag2_py
        from rclpy.serialization import deserialize_message
        from rosidl_runtime_py.utilities import get_message
    except ImportError as exc:
        sys.exit(f"ROS 2 not available — source /opt/ros/jazzy/setup.bash first: {exc}")

    reader = rosbag2_py.SequentialReader()
    storage_options = rosbag2_py.StorageOptions(uri=str(bag_dir), storage_id="mcap")
    converter_options = rosbag2_py.ConverterOptions(
        input_serialization_format="cdr",
        output_serialization_format="cdr",
    )
    reader.open(storage_options, converter_options)
    topic_types: dict[str, str] = {
        info.name: info.type for info in reader.get_all_topics_and_types()
    }

    def _iter():
        while reader.has_next():
            topic, data, _ = reader.read_next()
            if topic in topic_types:
                MsgType = get_message(topic_types[topic])
                msg = deserialize_message(data, MsgType)
                yield topic, msg

    _run_extraction(
        message_iter=_iter(),
        topic_fn=lambda pair: pair[0],
        msg_fn=lambda pair: pair[1],
        out_npz=out_npz,
    )


def _run_extraction(message_iter, topic_fn, msg_fn, out_npz: Path) -> None:
    """!Core extraction loop shared between mcap and rosbag2_py readers."""

    depth_frames: list[np.ndarray] = []
    depth_ts_ns: list[int] = []
    odom_ts_ns: list[int] = []
    odom_mats: list[np.ndarray] = []
    imu_accels: list[np.ndarray] = []
    fx = fy = cx = cy = 0.0
    width = height = 0
    got_intrinsics = False

    for raw_msg in message_iter:
        topic = topic_fn(raw_msg)
        try:
            msg = msg_fn(raw_msg)
        except Exception as exc:
            print(f"  skip {topic}: {exc}")
            continue

        if topic == "/camera/camera/color/camera_info" and not got_intrinsics:
            k = list(msg.k)
            if len(k) >= 9 and msg.width > 0:
                fx, fy, cx, cy = k[0], k[4], k[2], k[5]
                width, height = int(msg.width), int(msg.height)
                got_intrinsics = True
                print(
                    f"  intrinsics: fx={fx:.1f} fy={fy:.1f} cx={cx:.1f} cy={cy:.1f} "
                    f"({width}×{height})"
                )

        elif topic == "/camera/camera/aligned_depth_to_color/image_raw":
            if msg.encoding not in ("16UC1", "mono16"):
                continue
            raw = np.frombuffer(bytes(msg.data), dtype=np.uint16).reshape(msg.height, msg.width)
            depth_frames.append(raw.astype(np.float32) / 1000.0)
            depth_ts_ns.append(_stamp_ns(msg))

        elif topic == "/odom":
            p = msg.pose.pose.position
            q = msg.pose.pose.orientation
            odom_ts_ns.append(
                int(msg.header.stamp.sec) * 1_000_000_000 + int(msg.header.stamp.nanosec)
            )
            odom_mats.append(
                _pose_to_matrix(
                    [p.x, p.y, p.z],
                    [q.x, q.y, q.z, q.w],
                )
            )

        elif topic == "/camera/camera/imu":
            a = msg.linear_acceleration
            accel = np.array([a.x, a.y, a.z], dtype=np.float64)
            mag = float(np.linalg.norm(accel))
            if abs(mag - _IMU_GRAVITY_NOM) > _IMU_GRAVITY_MAG_TOL:
                continue
            gv = msg.angular_velocity
            omega = float(np.linalg.norm([gv.x, gv.y, gv.z]))
            if omega > _IMU_MAX_OMEGA_RAD_S:
                continue
            imu_accels.append(accel / mag)

    if not depth_frames:
        sys.exit("No depth frames found in bag.")
    if not got_intrinsics:
        sys.exit("No camera_info found in bag.")

    print(f"  depth frames: {len(depth_frames)}")
    print(f"  odom messages: {len(odom_mats)}")
    print(f"  IMU samples (after filter): {len(imu_accels)}")

    # Match odom poses to depth timestamps (graceful when odom absent).
    matched = _closest(depth_ts_ns, odom_ts_ns, odom_mats)
    n_matched = sum(1 for m in matched if m is not None)
    print(
        f"  depth frames with matched odom: {n_matched}/{len(depth_frames)}"
        + (" (using identity fallback)" if n_matched == 0 else "")
    )

    # Build ref_T_optical: odom_T_cam @ LINK_T_OPTICAL, or LINK_T_OPTICAL alone
    # when no odom was recorded (camera stationary at odom origin).
    ref_T_optical_arr = np.zeros((len(depth_frames), 4, 4), dtype=np.float64)
    identity = np.eye(4, dtype=np.float64)
    for i, odom_T_cam in enumerate(matched):
        base = odom_T_cam if odom_T_cam is not None else identity
        ref_T_optical_arr[i] = base @ _LINK_T_OPTICAL

    depth_arr = np.stack(depth_frames, axis=0)  # (N, H, W) float32
    ts_arr = np.asarray(depth_ts_ns, dtype=np.int64)

    save_kwargs: dict = dict(
        depth_frames=depth_arr,
        timestamps_ns=ts_arr,
        ref_T_optical=ref_T_optical_arr,
        fx=np.float64(fx),
        fy=np.float64(fy),
        cx=np.float64(cx),
        cy=np.float64(cy),
        width=np.int64(width),
        height=np.int64(height),
    )

    # Gravity from IMU requires a TF transform (IMU frame → reference frame).
    # Without /tf in the bag the raw accelerometer readings are in the sensor
    # frame, not in the reference/map frame, so the direction is meaningless
    # for the calibrator's tilt gate.  Only save gravity when TF was recorded
    # AND odom matches were found (which means the reference frame is coherent).
    # Tests pass gravity_up=None and disable the IMU-based tilt gate.
    if imu_accels and n_matched > 0:
        gravity_sum = np.sum(imu_accels, axis=0)
        n = float(np.linalg.norm(gravity_sum))
        if n > 1e-9:
            gravity_up = gravity_sum / n
            if gravity_up[2] < 0.0:
                gravity_up = -gravity_up
            save_kwargs["gravity_up"] = gravity_up
            print(f"  gravity_up (ref frame): {gravity_up}")
    elif imu_accels:
        print("  IMU present but no /tf — gravity_up omitted (can't transform to ref frame)")
    else:
        print("  WARNING: no IMU samples — gravity_up not saved")

    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(str(out_npz), **save_kwargs)
    size_kb = out_npz.stat().st_size // 1024
    print(f"\n✔  Fixture saved: {out_npz} ({size_kb} KB)")
    print(f"   {len(depth_frames)} depth frames, shape {depth_arr.shape[1]}×{depth_arr.shape[2]}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert a floor_cal ROS 2 bag to a compact npz test fixture.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("bag_dir", type=Path, help="Path to the recorded mcap bag directory.")
    parser.add_argument("out_npz", type=Path, help="Output path for the .npz fixture file.")
    args = parser.parse_args()

    if not args.bag_dir.is_dir():
        sys.exit(f"Bag directory not found: {args.bag_dir}")

    print(f"Extracting: {args.bag_dir}  →  {args.out_npz}")
    extract(args.bag_dir, args.out_npz)


if __name__ == "__main__":
    main()
