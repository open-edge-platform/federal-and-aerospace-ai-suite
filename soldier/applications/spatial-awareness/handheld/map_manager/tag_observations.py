# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Accumulate AprilTag sightings for the whole mapping run.

Positions are not decided here. Save-time placement reads ``map_samples``.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import numpy as np

from handheld.map_manager.apriltag_detector import TagDetection

_MIN_INTERVAL_S = 0.2
_MAX_SAMPLES = 300


@dataclass
class _Sighting:
    center_optical: np.ndarray
    t_map_optical: np.ndarray
    at: float

    def map_point(self) -> np.ndarray:
        hom = np.array(
            [
                self.center_optical[0],
                self.center_optical[1],
                self.center_optical[2],
                1.0,
            ],
            dtype=np.float64,
        )
        return (self.t_map_optical @ hom)[:3]


@dataclass
class _TagBucket:
    sightings: list[_Sighting] = field(default_factory=list)

    def add(self, sighting: _Sighting) -> None:
        if self.sightings and sighting.at - self.sightings[-1].at < _MIN_INTERVAL_S:
            return
        self.sightings.append(sighting)
        if len(self.sightings) > _MAX_SAMPLES:
            del self.sightings[: len(self.sightings) - _MAX_SAMPLES]


class TagObservationStore:
    """!Thread-safe sightings. ``placed_centers`` is set when a map is saved."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tags: dict[str, _TagBucket] = {}
        self._placed: dict[str, np.ndarray] = {}
        self._latest_overlays: list[dict] = []
        self._image_width = 0
        self._image_height = 0

    def clear(self) -> None:
        with self._lock:
            self._tags.clear()
            self._placed.clear()
            self._latest_overlays = []
            self._image_width = 0
            self._image_height = 0

    def ingest(
        self,
        detections: list[TagDetection],
        *,
        image_width: int = 0,
        image_height: int = 0,
        map_T_optical: np.ndarray | None = None,
    ) -> None:
        now = time.monotonic()
        pose = None
        if map_T_optical is not None:
            pose = np.asarray(map_T_optical, dtype=np.float64).reshape(4, 4)
        with self._lock:
            overlays = []
            for det in detections:
                overlays.append(
                    {
                        "tag_id": det.tag_id,
                        "corners": [[float(x), float(y)] for x, y in det.corners],
                        "localized": bool(det.localized),
                    }
                )
                if det.localized:
                    bucket = self._tags.setdefault(det.tag_id, _TagBucket())
                    if pose is None:
                        optical = np.asarray(det.center_map, dtype=np.float64).reshape(3)
                        t_map = np.eye(4, dtype=np.float64)
                    else:
                        optical = np.asarray(det.center_optical, dtype=np.float64).reshape(3)
                        t_map = pose
                    bucket.add(_Sighting(center_optical=optical, t_map_optical=t_map, at=now))
            self._latest_overlays = overlays
            if image_width > 0 and image_height > 0:
                self._image_width = int(image_width)
                self._image_height = int(image_height)

    def map_samples(self) -> dict[str, list[np.ndarray]]:
        """!Every stored sighting rebuilt in the map frame."""
        with self._lock:
            return {
                tid: [s.map_point() for s in bucket.sightings]
                for tid, bucket in self._tags.items()
                if bucket.sightings
            }

    def set_placed(self, centers: dict[str, np.ndarray]) -> None:
        with self._lock:
            self._placed = {
                str(tid): np.asarray(xyz, dtype=np.float64).reshape(3)
                for tid, xyz in centers.items()
            }

    def centers_map(self) -> dict[str, np.ndarray]:
        """!Centers chosen at save. Empty until a map is saved."""
        with self._lock:
            return {tid: xyz.copy() for tid, xyz in self._placed.items()}

    def manifest_fiducials(self, size_m: float) -> list[dict]:
        """!AprilTag centers in this method's map frame, for the artifact upload."""
        centers = self.centers_map()
        counts = self.counts()
        fiducials = []
        for tag_id, center in centers.items():
            fiducials.append(
                {
                    "type": "apriltag",
                    "family": "tag36h11",
                    "id": str(tag_id),
                    "size_m": float(size_m),
                    "t": [float(center[0]), float(center[1]), float(center[2])],
                    "observations": int(counts.get(tag_id, 0)),
                }
            )
        return fiducials

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {tid: len(b.sightings) for tid, b in self._tags.items()}

    def unique_count(self) -> int:
        with self._lock:
            return len(self._tags)

    def overlay_snapshot(self) -> dict:
        """!Latest frame quads for the camera HUD."""
        with self._lock:
            return {
                "tags": list(self._latest_overlays),
                "image_width": self._image_width,
                "image_height": self._image_height,
            }

    def summary(self) -> dict:
        with self._lock:
            return {
                "unique_tags": len(self._tags),
                "counts": {tid: len(b.sightings) for tid, b in self._tags.items()},
                "centers_map": {tid: xyz.tolist() for tid, xyz in self._placed.items()},
                "overlay_count": len(self._latest_overlays),
            }


_store = TagObservationStore()


def get_tag_store() -> TagObservationStore:
    return _store
