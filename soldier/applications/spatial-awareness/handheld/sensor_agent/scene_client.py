# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!
@file scene_client.py
@brief Scenescape REST API client for the handheld application.

Provides SceneClient — a thin wrapper around the Scenescape REST API that:
  - Authenticates and caches the token.
  - Creates or fetches the handheld child scene.
  - Uploads a GLB map file to the child scene's map field.

All requests use HTTPS. For local EN, pass ``ca_cert=False`` to skip verification.

Usage:
  client = SceneClient("https://localhost", ca_cert=False)
  client.login("<manager-username>", "<manager-password>")
  scene_uid = client.get_or_create_scene("handheld-01")
  client.upload_map(scene_uid, "/tmp/map.glb")
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
import uuid

import requests
import urllib3

log = logging.getLogger(__name__)


class UnsupportedManagerAPI(RuntimeError):
    """!The manager predates the endpoint (404/405); the caller may degrade gracefully."""


_UPLOAD_PROGRESS_INTERVAL_S = 0.2
_UPLOAD_ATTEMPTS = 3
_TRANSIENT_UPLOAD_ERRORS = (
    requests.exceptions.SSLError,
    requests.exceptions.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
)


def format_upload_progress(label: str, sent: int, total: int) -> str:
    """!Human-readable upload progress for the busy overlay."""
    total = max(int(total), 1)
    sent = min(max(int(sent), 0), total)
    pct = int((100 * sent) / total)
    return f"{label} — {sent / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({pct}%)"


class StreamingMultipart:
    """!Streaming multipart/form-data body that reports file-byte progress.

    ``read()`` is called by urllib3 as it writes to the socket, so progress
    tracks bytes actually leaving the device rather than a pre-encoded buffer.
    """

    def __init__(
        self,
        fields: list[tuple[str, str]],
        *,
        file_field: str,
        filename: str,
        path: str,
        content_type: str,
        on_progress=None,
    ):
        self._boundary = "----HandheldFormBoundary" + uuid.uuid4().hex
        head_parts = []
        for name, value in fields:
            head_parts.append(
                f"--{self._boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n'
                f"\r\n"
                f"{value}\r\n"
            )
        safe_name = os.path.basename(filename).replace('"', "_")
        head_parts.append(
            f"--{self._boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{safe_name}"\r\n'
            f"Content-Type: {content_type}\r\n"
            f"\r\n"
        )
        self._head = "".join(head_parts).encode("utf-8")
        self._tail = f"\r\n--{self._boundary}--\r\n".encode()
        self._path = path
        self._file_size = int(os.path.getsize(path))
        self._total = len(self._head) + self._file_size + len(self._tail)
        self._state = 0
        self._off = 0
        self._fh = None
        self._file_sent = 0
        self._on_progress = on_progress
        self._last_report_at = 0.0
        if on_progress:
            on_progress(0, self._file_size)

    @property
    def content_type(self) -> str:
        return f"multipart/form-data; boundary={self._boundary}"

    def __len__(self) -> int:
        return self._total

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def _report(self, force: bool = False) -> None:
        if not self._on_progress:
            return
        now = time.monotonic()
        if (
            not force
            and self._file_sent < self._file_size
            and now - self._last_report_at < _UPLOAD_PROGRESS_INTERVAL_S
        ):
            return
        self._last_report_at = now
        self._on_progress(self._file_sent, self._file_size)

    def read(self, amt=None) -> bytes:
        if amt is None or amt < 0:
            amt = 65536
        else:
            amt = min(int(amt), 65536)
        if amt == 0 or self._state >= 3:
            return b""
        chunks: list[bytes] = []
        remaining = amt
        while remaining > 0 and self._state < 3:
            if self._state == 0:
                take = self._head[self._off : self._off + remaining]
                self._off += len(take)
                chunks.append(take)
                remaining -= len(take)
                if self._off >= len(self._head):
                    self._state = 1
                    self._off = 0
                    self._fh = open(self._path, "rb")
            elif self._state == 1:
                assert self._fh is not None
                take = self._fh.read(remaining)
                if take:
                    chunks.append(take)
                    remaining -= len(take)
                    self._file_sent += len(take)
                if not take or self._file_sent >= self._file_size:
                    self._fh.close()
                    self._fh = None
                    self._state = 2
                    self._off = 0
            else:
                take = self._tail[self._off : self._off + remaining]
                self._off += len(take)
                chunks.append(take)
                remaining -= len(take)
                if self._off >= len(self._tail):
                    self._state = 3
        data = b"".join(chunks)
        self._report(force=self._state >= 3)
        return data


class SceneClient:
    """!Thin REST client for the Scenescape manager API.

    @param base_url  Base URL of the Scenescape web service, e.g. ``https://localhost``.
    @param ca_cert   Path to the Scenescape CA certificate (PEM) for TLS verification.
                     Pass ``False`` to disable verification (not recommended in production).
    """

    def __init__(self, base_url: str, ca_cert: str | bool = True):
        self._base = base_url.rstrip("/")
        self._ca_cert = ca_cert
        self._session = requests.Session()

        if ca_cert is False:
            self._session.verify = False
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            log.debug("Scenescape client: TLS verify disabled")
        elif isinstance(ca_cert, str):
            path = os.path.expanduser(ca_cert)
            if os.path.isfile(path):
                self._session.verify = path
            else:
                log.warning("Scenescape CA cert not found (%s) — TLS verify disabled", path)
                self._session.verify = False
                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        else:
            self._session.verify = ca_cert

        # Bound all manager API calls so UI operations fail-fast instead of hanging.
        self._http_timeout_s = float(os.getenv("SCENESCAPE_HTTP_TIMEOUT_S", "12"))
        # Map GLBs and mapping bundles are multi-MB; a flat REST timeout aborts the
        # write and leaves a newly created scene empty. _payload_timeout_s() grows
        # with file size so Link / Send Map can finish a large mesh.
        self._upload_timeout_s = float(os.getenv("SCENESCAPE_UPLOAD_TIMEOUT_S", "120"))
        self._token: str | None = None

    def _payload_timeout_s(self, path: str) -> float:
        """!Socket timeout for uploading *path*, growing with file size."""
        try:
            size_mb = max(os.path.getsize(path) / (1024 * 1024), 0.0)
        except OSError:
            return self._upload_timeout_s
        return max(self._upload_timeout_s, 60.0 + size_mb * 2.0)

    def _upload_request_timeout(self, path: str) -> float:
        """!Timeout used for connect, SSL write, and waiting for the response.

        urllib3 applies the *connect* timeout while sending the request body
        (``conn.timeout = connect_timeout`` before ``conn.request()``). A
        ``(12, 213)`` tuple therefore aborts a slow 80 MB write after 12s with
        ``TimeoutError: The write operation timed out``, which is what Send Map
        was hitting. One budget covers the whole upload.
        """
        return self._payload_timeout_s(path)

    @property
    def token(self) -> str | None:
        """!The current DRF auth token, or None if not authenticated."""
        return self._token

    # ── Authentication ────────────────────────────────────────────────────────

    def login(self, username: str, password: str) -> None:
        """!Obtain a DRF auth token and attach it to all future requests.

        @param username  Scenescape username.
        @param password  Scenescape password.
        @raises RuntimeError if authentication fails.
        """
        resp = self._session.post(
            f"{self._base}/api/v1/auth",
            json={"username": username, "password": password},
            timeout=self._http_timeout_s,
        )
        if resp.status_code != 200:
            body = (resp.text or "")[:200]
            # 401/403 from a live manager almost always means bad credentials.
            if resp.status_code in (401, 403) or "not authenticated" in body.lower():
                raise RuntimeError(f"Incorrect password or username (HTTP {resp.status_code})")
            raise RuntimeError(f"Scenescape login failed ({resp.status_code}): {body}")
        self._token = resp.json()["token"]
        self._session.headers["Authorization"] = f"Token {self._token}"
        log.debug("Authenticated to Scenescape as %s", username)

    def login_with_token(self, token: str) -> None:
        """!Authenticate using an existing DRF token (skips username/password).

        Validates the token by fetching the scene list; raises RuntimeError if
        the token is expired or invalid.

        @param token  DRF auth token string.
        @raises RuntimeError if the token is rejected by the server.
        """
        self._token = token
        self._session.headers["Authorization"] = f"Token {token}"
        # Probe the API to confirm the token is still valid.
        resp = self._session.get(f"{self._base}/api/v1/scenes", timeout=self._http_timeout_s)
        if resp.status_code == 401:
            self._token = None
            self._session.headers.pop("Authorization", None)
            raise RuntimeError("Stored token is invalid or expired — please re-enter password")
        resp.raise_for_status()
        log.debug("Authenticated to Scenescape with stored token")

    # ── Scene management ──────────────────────────────────────────────────────

    def list_scenes(self) -> list[dict]:
        """!Return all scenes visible to the authenticated user.

        @return List of scene dicts as returned by the API.
        """
        resp = self._session.get(f"{self._base}/api/v1/scenes", timeout=self._http_timeout_s)
        resp.raise_for_status()
        body = resp.json()
        # DRF paginated response uses 'results'; older builds used 'data'
        return body.get("results", body.get("data", []))

    def get_or_create_scene(self, name: str) -> str:
        """!Return the UID of a scene with the given name, creating it if absent.

        @param name  Human-readable scene name (must be unique on the server).
        @return      UUID string of the scene.
        """
        for scene in self.list_scenes():
            if scene.get("name") == name:
                uid = scene["uid"]
                log.info("Found existing scene '%s' (uid=%s)", name, uid)
                return uid

        resp = self._session.post(
            f"{self._base}/api/v1/scene",
            json={"name": name},
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"Failed to create scene '{name}' ({resp.status_code}): {resp.text[:200]}"
            )
        uid = resp.json()["uid"]
        log.info("Created scene '%s' (uid=%s)", name, uid)
        return uid

    # ── Map upload ────────────────────────────────────────────────────────────

    def delete_scene(self, scene_uid: str) -> None:
        """!Delete a scene by UUID."""
        resp = self._session.delete(
            f"{self._base}/api/v1/scene/{scene_uid}",
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 204, 404):
            raise RuntimeError(f"Scene delete failed ({resp.status_code}): {resp.text[:200]}")
        log.info("Deleted scene %s", scene_uid)

    def _stage_upload_glb(self, glb_path: str) -> tuple[str, str]:
        """!Return (temp upload path, filename) with ``T_scene_map`` applied for Scenescape."""
        from handheld.glb_export.coordinate_frames import stage_glb_for_scenescape_upload
        from handheld.map_manager import get_manager

        fd, staged_path = tempfile.mkstemp(suffix=".glb", prefix="handheld_upload_")
        os.close(fd)
        align = get_manager().scene_frame().T_scene_map()
        stage_glb_for_scenescape_upload(glb_path, staged_path, align)
        return staged_path, os.path.basename(glb_path)

    def _request_multipart(
        self,
        method: str,
        url: str,
        *,
        fields: list[tuple[str, str]],
        file_field: str,
        filename: str,
        path: str,
        content_type: str,
        timeout,
        on_progress=None,
    ):
        """!POST/PUT a file as streaming multipart/form-data with byte progress.

        Drop the keep-alive pool before each attempt. Reusing the TLS socket from
        the preceding mesh upload is a common SSLEOFError on the much larger
        mapping-bundle PUT — urllib3 reports it as "Max retries exceeded" even
        when the adapter is configured for zero retries.
        """
        last_exc: BaseException | None = None
        self._drop_pooled_connections()
        for attempt in range(1, _UPLOAD_ATTEMPTS + 1):
            body = StreamingMultipart(
                fields,
                file_field=file_field,
                filename=filename,
                path=path,
                content_type=content_type,
                on_progress=on_progress,
            )
            try:
                return self._session.request(
                    method,
                    url,
                    data=body,
                    headers={
                        "Content-Type": body.content_type,
                        "Content-Length": str(len(body)),
                    },
                    timeout=timeout,
                )
            except _TRANSIENT_UPLOAD_ERRORS as exc:
                last_exc = exc
                log.warning(
                    "Upload %s %s failed (attempt %d/%d): %s",
                    method,
                    url,
                    attempt,
                    _UPLOAD_ATTEMPTS,
                    exc,
                )
                self._drop_pooled_connections()
                if attempt >= _UPLOAD_ATTEMPTS:
                    raise
            finally:
                body.close()
        raise last_exc  # pragma: no cover

    def _drop_pooled_connections(self) -> None:
        """!Close idle keep-alive sockets so the next request opens a fresh TLS session."""
        close = getattr(self._session, "close", None)
        if callable(close):
            close()

    def _create_scene_with_map(
        self,
        scene_name: str,
        staged_path: str,
        filename: str,
        *,
        on_progress=None,
        mesh_transform: dict[str, list[float]] | None = None,
    ) -> str:
        """!Create a scene and upload *staged_path* in one POST (manager create path)."""
        timeout = self._upload_request_timeout(staged_path)
        log.info(
            "Creating scene '%s' with map %s (%.1f MB, write timeout %.0fs)",
            scene_name,
            filename,
            os.path.getsize(staged_path) / (1024 * 1024),
            timeout,
        )
        fields = [
            ("name", scene_name),
            ("map_type", "map_upload"),
            *self._mesh_upload_fields(staged_path, mesh_transform),
        ]

        def _post(post_fields):
            return self._request_multipart(
                "POST",
                f"{self._base}/api/v1/scene",
                fields=post_fields,
                file_field="map",
                filename=filename,
                path=staged_path,
                content_type="model/gltf-binary",
                timeout=timeout,
                on_progress=on_progress,
            )

        resp = _post(fields)
        legacy_fields = None
        if self._is_legacy_manager_error(resp):
            log.warning("Manager predates mesh placement fields — creating with the GLB alone")
            legacy_fields, fields = (
                fields,
                [(k, v) for (k, v) in fields if k not in self._LEGACY_UNSUPPORTED_FIELDS],
            )
            resp = _post(fields)
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"GLB upload failed ({resp.status_code}): {resp.text[:300]}")
        uid = resp.json()["uid"]
        if legacy_fields is not None:
            self._place_mesh_json(uid, legacy_fields)
        log.info("Created scene '%s' with map (uid=%s)", scene_name, uid)
        return uid

    _LEGACY_UNSUPPORTED_FIELDS = (
        "map_contributor",
        "source",
        "mesh_translation",
        "mesh_rotation",
        "mesh_scale",
    )

    @staticmethod
    def _mesh_upload_fields(staged_path, mesh_transform):
        from handheld.glb_export.coordinate_frames import z_up_scene_placement

        placement = z_up_scene_placement(staged_path)
        for component, values in (mesh_transform or {}).items():
            if component not in ("translation", "rotation", "scale"):
                raise ValueError(f"Unknown mesh transform component: {component}")
            if len(values) != 3 or any(
                isinstance(value, bool) or not isinstance(value, (int, float)) for value in values
            ):
                raise ValueError(f"Mesh {component} must contain three numbers")
            placement[f"mesh_{component}"] = values
        return [(key, json.dumps(value, allow_nan=False)) for key, value in placement.items()]

    def _find_scene_uid_by_name(self, scene_name: str) -> str | None:
        """!Return an existing scene UID by name, or None when absent."""
        for scene in self.list_scenes():
            if scene.get("name") == scene_name:
                return scene.get("uid")
        return None

    def ensure_scene_uid(self, scene_uid: str, scene_name: str) -> str:
        """!Return a valid scene UID, reusing existing scene_name when possible.

        Resolution order:
          1. keep *scene_uid* if it still exists
          2. relink to existing scene with *scene_name*
          3. create *scene_name*
        """
        uid = (scene_uid or "").strip()
        name = (scene_name or "").strip()
        if uid:
            try:
                self.get_scene(uid)
                return uid
            except requests.HTTPError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status != 404:
                    raise
            except Exception:
                log.debug("Could not validate scene uid=%s", uid, exc_info=True)

        existing_uid = self._find_scene_uid_by_name(name) if name else None
        if existing_uid:
            log.info("Resolved scene '%s' to existing uid=%s", name, existing_uid)
            return existing_uid
        if not name:
            raise RuntimeError("Cannot resolve scene without a scene name")
        created_uid = self.get_or_create_scene(name)
        log.info("Resolved scene by creating '%s' (uid=%s)", name, created_uid)
        return created_uid

    def create_scene_with_map(
        self,
        scene_name: str,
        glb_path: str,
        *,
        on_progress=None,
        mesh_transform: dict[str, list[float]] | None = None,
    ) -> str:
        """!Create a scene whose ``map`` is *glb_path* in one POST.

        Empty ``POST {name}`` then a follow-up map update leaves a blank scene when
        the GLB write times out.  The manager create-with-file path is the reliable
        way to publish a first map.
        """
        if not os.path.exists(glb_path):
            raise FileNotFoundError(f"GLB file not found: {glb_path}")
        staged_path, filename = self._stage_upload_glb(glb_path)
        try:
            scene_uid = self._create_scene_with_map(
                scene_name,
                staged_path,
                filename,
                on_progress=on_progress,
                mesh_transform=mesh_transform,
            )
            return scene_uid
        finally:
            try:
                os.remove(staged_path)
            except OSError:
                pass

    def upload_map(
        self,
        scene_uid: str,
        glb_path: str,
        *,
        scene_name: str | None = None,
        allow_recreate_on_500: bool = False,
        on_progress=None,
        map_contributor: str | None = None,
        source: str = "rtabmap",
        mesh_transform: dict[str, list[float]] | None = None,
    ) -> str:
        """!Upload a GLB file as the map for a scene.

        Handheld ``baseline.glb`` is floor-aligned **z-up** (same as the local viewer).
        Placement is sent with the mesh so the scene and its revision share the
        same transform. ``mesh_transform`` applies to the staged scene-frame GLB;
        it accepts translation, XYZ rotation in degrees, and scale triples.

        Scenescape manager <=2026.2.0-dev may mishandle map-only partial updates.
        When *allow_recreate_on_500* is True and *scene_name* is provided, a 500
        triggers delete+recreate fallback via the working create path. Managers
        without ``source``/``map_contributor`` or multipart ``mesh_*`` parsing get
        the GLB alone, followed by a JSON placement update.

        @param scene_uid  UUID of the scene to update.
        @param glb_path   Absolute path to floor-aligned .glb (z-up map frame).
        @param scene_name Optional scene name for recreate fallback on HTTP 500.
        @param allow_recreate_on_500  Whether HTTP 500 on map update may trigger
                        delete+recreate fallback.
        @return                       Scene UUID (may differ after recreate fallback).
        @raises FileNotFoundError if glb_path does not exist.
        @raises RuntimeError on API error.
        """
        if not os.path.exists(glb_path):
            raise FileNotFoundError(f"GLB file not found: {glb_path}")

        previous_map_url: str | None = None
        try:
            previous_map_url = self.get_scene(scene_uid).get("map")
        except Exception:
            # Best-effort probe only; upload may still succeed without pre-state.
            log.debug("Could not read existing scene map before upload", exc_info=True)

        staged_path, filename = self._stage_upload_glb(glb_path)
        try:
            url = f"{self._base}/api/v1/scene/{scene_uid}"
            timeout = self._upload_request_timeout(staged_path)
            log.info(
                "Uploading map %s to scene %s (%.1f MB, write timeout %.0fs)",
                filename,
                scene_uid,
                os.path.getsize(staged_path) / (1024 * 1024),
                timeout,
            )
            fields = [
                ("map_type", "map_upload"),
                *self._mesh_upload_fields(staged_path, mesh_transform),
            ]
            if map_contributor:
                fields.append(("map_contributor", str(map_contributor)[:200]))
            if source:
                fields.append(("source", str(source)))

            def _post(post_fields):
                response = self._request_multipart(
                    "POST",
                    url,
                    fields=post_fields,
                    file_field="map",
                    filename=filename,
                    path=staged_path,
                    content_type="model/gltf-binary",
                    timeout=timeout,
                    on_progress=on_progress,
                )
                return response

            resp = _post(fields)
            # Older managers reject source/map_contributor as unknown fields and
            # cannot parse multipart mesh_* strings. Send the GLB alone, then place it.
            legacy_fields = None
            if self._is_legacy_manager_error(resp):
                log.warning("Manager predates map metadata — uploading the GLB alone")
                legacy_fields, fields = (
                    fields,
                    [(k, v) for (k, v) in fields if k not in self._LEGACY_UNSUPPORTED_FIELDS],
                )
                resp = _post(fields)
                if resp.status_code in (200, 201):
                    self._place_mesh_json(scene_uid, legacy_fields)

            if resp.status_code not in (200, 201):
                if resp.status_code == 404 and scene_name:
                    existing_uid = self._find_scene_uid_by_name(scene_name)
                    if existing_uid and existing_uid != scene_uid:
                        log.warning(
                            "Scene %s not found (404); relinking to existing '%s' (%s)",
                            scene_uid,
                            scene_name,
                            existing_uid,
                        )
                        scene_uid = existing_uid
                        url = f"{self._base}/api/v1/scene/{scene_uid}"
                        retry = _post(fields)
                        if retry.status_code not in (200, 201, 500):
                            raise RuntimeError(
                                f"GLB upload failed after relink ({retry.status_code}): "
                                f"{retry.text[:300]}"
                            )
                        if retry.status_code == 500:
                            log.warning(
                                "Relinked scene map update returned 500 for %s; will verify commit",
                                scene_uid,
                            )
                        log.info("Recovered upload by relinking to scene %s", scene_uid)
                    else:
                        log.warning(
                            "Scene %s not found (404) during map upload — creating '%s' with map",
                            scene_uid,
                            scene_name,
                        )
                        scene_uid = self._create_scene_with_map(
                            scene_name,
                            staged_path,
                            filename,
                            on_progress=on_progress,
                            mesh_transform=mesh_transform,
                        )
                        # Continue with metadata placement + caller camera registration on new UID.
                        log.info("Recovered upload by creating replacement scene %s", scene_uid)
                else:
                    recovered_after_500 = False
                    if resp.status_code == 500:
                        try:
                            current_map_url = self.get_scene(scene_uid).get("map")
                            if current_map_url and current_map_url != previous_map_url:
                                recovered_after_500 = True
                                log.warning(
                                    "Scene map update returned 500 for %s, but map committed "
                                    "(%s -> %s)",
                                    scene_uid,
                                    previous_map_url,
                                    current_map_url,
                                )
                        except Exception:
                            log.debug("Could not verify scene map after HTTP 500", exc_info=True)

                    if recovered_after_500:
                        log.info("Continuing after recoverable 500 on scene %s", scene_uid)
                    elif resp.status_code == 500 and scene_name and allow_recreate_on_500:
                        log.warning(
                            "Scene map update failed (500) for %s — recreating scene '%s'",
                            scene_uid,
                            scene_name,
                        )
                        self.delete_scene(scene_uid)
                        scene_uid = self._create_scene_with_map(
                            scene_name,
                            staged_path,
                            filename,
                            on_progress=on_progress,
                            mesh_transform=mesh_transform,
                        )
                    else:
                        raise RuntimeError(
                            f"GLB upload failed ({resp.status_code}): {resp.text[:300]}"
                        )
            else:
                log.info("Uploaded map %s to scene %s", filename, scene_uid)

        finally:
            try:
                os.remove(staged_path)
            except OSError:
                pass

        return scene_uid

    @staticmethod
    def _sha256_file(path: str) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _api_error_detail(resp, *, fallback: str = "") -> str:
        """!Prefer the manager JSON ``error`` field (safe public messages)."""
        try:
            body = resp.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, str) and err.strip():
                return err.strip()
        text = (getattr(resp, "text", None) or "").strip()
        if text:
            return text[:300]
        return fallback

    @classmethod
    def _api_error(cls, resp, prefix: str) -> str:
        """!Build ``Prefix (status): detail`` using the manager public error when present."""
        detail = cls._api_error_detail(resp)
        if detail:
            return f"{prefix} ({resp.status_code}): {detail}"
        return f"{prefix} ({resp.status_code})"

    @staticmethod
    def _is_legacy_manager_error(resp) -> bool:
        """!400 from a manager without source/map_contributor or multipart mesh_* parsing."""
        if getattr(resp, "status_code", None) != 400:
            return False
        try:
            body = resp.json()
        except Exception:
            body = None
        if isinstance(body, dict):
            for key, val in body.items():
                joined = (
                    " ".join(str(x) for x in val) if isinstance(val, list) else str(val)
                ).lower()
                if key in ("map_contributor", "source") and "unknown field" in joined:
                    return True
                if key.startswith("mesh_") and "must be a list" in joined:
                    return True
            return False
        lower = (getattr(resp, "text", None) or "")[:500].lower()
        return "unknown field" in lower and ("source" in lower or "map_contributor" in lower)

    def _place_mesh_json(self, scene_uid: str, fields) -> None:
        """!Older managers only parse mesh_* placement from a JSON body."""
        payload = {k: json.loads(v) for k, v in fields if k.startswith("mesh_")}
        resp = self._session.post(
            f"{self._base}/api/v1/scene/{scene_uid}",
            json=payload,
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Mesh placement failed ({resp.status_code}): {resp.text[:300]}")

    def get_scene(self, scene_uid: str) -> dict:
        """!Fetch a single scene record including map URL metadata.

        @param scene_uid  UUID of the scene.
        @return           Scene dict from the API.
        """
        resp = self._session.get(
            f"{self._base}/api/v1/scene/{scene_uid}",
            timeout=self._http_timeout_s,
        )
        resp.raise_for_status()
        return resp.json()

    # ── World-model reconstruction (manager-owned job) ──────────────────────

    def start_reconstruction(
        self,
        scene_uid: str,
        *,
        mesh_type: str = "mesh",
        max_images: int | None = None,
    ) -> dict:
        """!Ask the manager to reconstruct from the scene's ``keyframes`` artifact.

        @return  ``{"request_id", "method", ...}`` for :meth:`reconstruction_status`.
        """
        body: dict = {"mesh_type": mesh_type}
        if max_images:
            body["max_images"] = int(max_images)
        resp = self._session.post(
            f"{self._base}/api/v1/scene/{scene_uid}/reconstruct",
            json=body,
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 202):
            detail = ""
            try:
                detail = resp.json().get("error") or ""
            except ValueError:
                detail = resp.text[:200]
            raise RuntimeError(f"reconstruct ({resp.status_code}): {detail}")
        return resp.json()

    def reconstruction_status(self, scene_uid: str, request_id: str) -> dict:
        """!Poll a reconstruction job; ``finalized`` + ``artifact`` once stored."""
        resp = self._session.get(
            f"{self._base}/api/v1/scene/{scene_uid}/reconstruct/{request_id}",
            timeout=self._http_timeout_s,
        )
        try:
            body = resp.json()
        except ValueError:
            body = {"success": False, "error": resp.text[:200]}
        if resp.status_code >= 400 and "error" not in body:
            body["error"] = f"HTTP {resp.status_code}"
        return body

    def mapping_service_status(self) -> dict:
        """!``{available, ready, method}`` for the manager's mapping service.

        Older managers have no such endpoint; report unavailable rather than raise.
        """
        resp = self._session.get(
            f"{self._base}/api/v1/mapping-service/status",
            timeout=self._http_timeout_s,
        )
        if resp.status_code != 200:
            return {"available": False, "error": f"HTTP {resp.status_code}"}
        try:
            body = resp.json()
        except ValueError:
            return {"available": False, "error": "bad response"}
        return {
            "available": bool(body.get("available")),
            "ready": bool(body.get("ready")),
            "method": body.get("method"),
            "error": body.get("error", ""),
        }

    def list_calibration_markers(self, scene_uid: str) -> list[dict]:
        """!List CalibrationMarker rows for *scene_uid* (paginated results flattened)."""
        results: list[dict] = []
        url = f"{self._base}/api/v1/calibrationmarkers"
        params = {"scene": scene_uid}
        while url:
            resp = self._session.get(url, params=params, timeout=self._http_timeout_s)
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, list):
                results.extend(payload)
                break
            results.extend(payload.get("results") or [])
            url = payload.get("next")
            params = None
        return results

    def upsert_calibration_marker(self, payload: dict) -> dict:
        """!Create or update a CalibrationMarker (superuser token required to write)."""
        marker_id = str(payload.get("marker_id") or "").strip()
        if not marker_id:
            raise ValueError("marker_id is required")
        url = f"{self._base}/api/v1/calibrationmarker/{marker_id}"
        resp = self._session.get(url, timeout=self._http_timeout_s)
        if resp.status_code == 404:
            create = self._session.post(
                f"{self._base}/api/v1/calibrationmarker",
                json=payload,
                timeout=self._http_timeout_s,
            )
            if create.status_code not in (200, 201):
                raise RuntimeError(
                    f"CalibrationMarker create failed ({create.status_code}): {create.text[:300]}"
                )
            return create.json()
        resp.raise_for_status()
        update = self._session.put(url, json=payload, timeout=self._http_timeout_s)
        if update.status_code not in (200, 201):
            # Some manager builds accept POST for partial update.
            update = self._session.post(url, json=payload, timeout=self._http_timeout_s)
        if update.status_code not in (200, 201):
            raise RuntimeError(
                f"CalibrationMarker update failed ({update.status_code}): {update.text[:300]}"
            )
        return update.json()

    def download_map(self, scene_uid: str, dest_path: str) -> None:
        """!Download the scene's committed GLB map to a local file.

        @param scene_uid   UUID of the scene.
        @param dest_path   Destination path for the .glb file.
        @raises RuntimeError if the scene has no map or download fails.
        """
        scene = self.get_scene(scene_uid)
        map_url = scene.get("map")
        if not map_url:
            raise RuntimeError(f"Scene {scene_uid} has no map uploaded")

        if map_url.startswith("/"):
            map_url = f"{self._base}{map_url}"

        resp = self._session.get(map_url, stream=True, timeout=self._http_timeout_s)
        if resp.status_code != 200:
            raise RuntimeError(f"Map download failed ({resp.status_code}): {resp.text[:200]}")
        with open(dest_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)
        log.info("Downloaded map for scene %s → %s", scene_uid, dest_path)

    # ── Shared mapping-session bundle (SLAM DB + baseline, not the viewer GLB) ──

    def get_mapping_bundle_meta(self, scene_uid: str, *, method: str = "rtabmap") -> dict:
        """!Return the current mapping artifact for *method* without downloading it."""
        scene = self.get_scene(scene_uid)
        head = None
        for item in scene.get("mapping_artifacts") or []:
            if item.get("method") == method:
                head = item
                break
        head = head or {}
        return {
            "has_mapping_bundle": bool(head),
            "mapping_bundle_updated": head.get("created"),
            "mapping_bundle_contributor": head.get("contributor") or "",
            "sha256": head.get("sha256") or "",
            "fiducials": head.get("fiducials") or [],
        }

    def upload_mapping_bundle(
        self,
        scene_uid: str,
        bundle_path: str,
        *,
        method: str = "rtabmap",
        contributor: str | None = None,
        fiducials: list | None = None,
        on_progress=None,
    ) -> None:
        """!Upload a mapping-session bundle (.zip of SLAM artifacts) for *scene_uid*.

        Replaces *method*'s current bundle. A ``mesh.glb`` member would also
        replace *method*'s current mesh; the handheld sends the mesh separately
        via upload_map, so its bundles carry no mesh.

        @param bundle_path   Path to the local .zip bundle (see mapping_bundle.build_bundle).
        @param contributor   Optional identifier (e.g. camera_id) for basic provenance.
        @raises FileNotFoundError if bundle_path does not exist.
        @raises RuntimeError on API error.
        """
        if not os.path.exists(bundle_path):
            raise FileNotFoundError(f"Mapping bundle not found: {bundle_path}")

        url = f"{self._base}/api/v1/scene/{scene_uid}/mapping-artifacts/{method}"
        size_mb = os.path.getsize(bundle_path) / (1024 * 1024)
        timeout = self._upload_request_timeout(bundle_path)
        fields = [
            ("sha256", self._sha256_file(bundle_path)),
            ("contributor", contributor or ""),
        ]
        if fiducials is not None:
            fields.append(("fiducials", json.dumps(fiducials)))
        log.info(
            "PUT mapping artifact %.1f MB → %s (timeout=%.0fs, contributor=%s)",
            size_mb,
            url,
            timeout,
            contributor or "",
        )
        resp = self._request_multipart(
            "PUT",
            url,
            fields=fields,
            file_field="bundle",
            filename=os.path.basename(bundle_path),
            path=bundle_path,
            content_type="application/zip",
            timeout=timeout,
            on_progress=on_progress,
        )
        if resp.status_code in (404, 405):
            raise UnsupportedManagerAPI("this manager does not keep mapping bundles")
        if resp.status_code != 200:
            raise RuntimeError(self._api_error(resp, "Mapping bundle upload failed"))
        log.info("Uploaded mapping bundle for scene %s", scene_uid)

    def download_mapping_bundle(
        self,
        scene_uid: str,
        dest_path: str,
        *,
        method: str = "rtabmap",
    ) -> bool:
        """!Download the scene's shared mapping bundle to *dest_path*.

        @return True if a bundle was downloaded, False if the scene has none yet.
        @raises RuntimeError on API error other than "no bundle".
        """
        url = f"{self._base}/api/v1/scene/{scene_uid}/mapping-artifacts/{method}"
        resp = self._session.get(
            url,
            stream=True,
            timeout=max(self._upload_timeout_s, 600.0),
        )
        if resp.status_code == 404:
            return False
        if resp.status_code != 200:
            raise RuntimeError(
                f"Mapping bundle download failed ({resp.status_code}): {resp.text[:200]}"
            )
        with open(dest_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)
        expected = (resp.headers.get("X-Scenescape-Sha256") or "").strip().lower()
        if expected and self._sha256_file(dest_path) != expected:
            raise RuntimeError("Downloaded mapping artifact digest does not match")
        log.info("Downloaded mapping artifact for scene %s → %s", scene_uid, dest_path)
        return True

    # ── Camera registration ─────────────────────────────────────────────────────

    def list_cameras(self, scene_uid: str | None = None) -> list[dict]:
        """!Return cameras, optionally filtered by scene UUID."""
        params = {"scene": scene_uid} if scene_uid else None
        resp = self._session.get(
            f"{self._base}/api/v1/cameras",
            params=params,
            timeout=self._http_timeout_s,
        )
        resp.raise_for_status()
        body = resp.json()
        return body.get("results", body.get("data", []))

    def camera_on_scene(self, scene_uid: str, sensor_id: str) -> bool:
        """!True when *sensor_id* is already attached to *scene_uid*."""
        return self._camera_present_on_scene(scene_uid, sensor_id)

    def _camera_present_on_scene(self, scene_uid: str, sensor_id: str) -> bool:
        """!True when *sensor_id* is already attached to *scene_uid*."""
        try:
            for cam in self.list_cameras(scene_uid):
                if cam.get("uid") == sensor_id or cam.get("sensor_id") == sensor_id:
                    return True
        except Exception:
            log.debug("Could not verify camera presence on scene", exc_info=True)
        return False

    @staticmethod
    def _camera_pose_locked(info: dict | None, default: bool = False) -> bool:
        """!Resolve ``pose_locked`` from a camera payload (missing → *default*)."""
        if not info or "pose_locked" not in info or info.get("pose_locked") is None:
            return bool(default)
        return bool(info.get("pose_locked"))

    @staticmethod
    def _camera_matches(existing: dict, payload: dict, tol: float = 0.5) -> bool:
        """!True when the stored camera already has this scene, name, lock and intrinsics."""
        if str(existing.get("scene") or "") != str(payload["scene"]):
            return False
        if str(existing.get("name") or "") != str(payload["name"]):
            return False
        # Omitted pose_locked matches the new-create default (unlocked). Migrated
        # databases always return the field after backfilling existing cams locked.
        want_locked = SceneClient._camera_pose_locked(payload, default=False)
        have_locked = SceneClient._camera_pose_locked(existing, default=False)
        if have_locked != want_locked:
            return False
        stored = existing.get("intrinsics") or {}
        want = payload["intrinsics"]
        try:
            if not all(
                abs(float(stored.get(k)) - float(want[k])) <= tol for k in ("fx", "fy", "cx", "cy")
            ):
                return False
        except (TypeError, ValueError):
            return False
        want_res = payload.get("resolution")
        if want_res is None:
            return True
        have_res = existing.get("resolution")
        try:
            want_w, want_h = SceneClient._resolution_wh(want_res)
            have_w, have_h = SceneClient._resolution_wh(have_res)
        except (TypeError, ValueError):
            return False
        return have_w == want_w and have_h == want_h

    @staticmethod
    def _resolution_wh(resolution) -> tuple[int, int]:
        """!Normalize ``[w,h]`` or ``{width,height}`` to integer width/height."""
        if isinstance(resolution, (list, tuple)) and len(resolution) == 2:
            width, height = resolution
        elif isinstance(resolution, dict):
            width, height = resolution.get("width"), resolution.get("height")
        else:
            raise ValueError("resolution must be [width, height] or {width, height}")
        if width is None or height is None:
            raise ValueError("resolution must provide both width and height")
        return int(width), int(height)

    def ensure_camera_pose_locked(
        self,
        *,
        scene_uid: str,
        sensor_id: str,
        pose_locked: bool,
    ) -> None:
        """!Lock-only camera update (no name / calibration rewrite)."""
        if not isinstance(pose_locked, bool):
            raise ValueError("pose_locked must be a boolean")
        resp = self._session.post(
            f"{self._base}/api/v1/camera/{sensor_id}",
            json={"scene": scene_uid, "pose_locked": pose_locked},
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"Camera pose_locked update failed ({resp.status_code}): {resp.text[:300]}"
            )
        log.info("Set camera '%s' pose_locked=%s on scene %s", sensor_id, pose_locked, scene_uid)

    def get_or_create_camera(
        self,
        *,
        scene_uid: str,
        sensor_id: str,
        name: str | None = None,
        intrinsics: dict,
        resolution: dict | None = None,
        only_missing: bool = False,
        pose_locked: bool | None = None,
    ) -> str:
        """!Register a camera on *scene_uid*, or update intrinsics when it exists.

        Static pose is identity — handheld SLAM pose arrives per frame in MQTT
        ``extrinsics``, so handheld cameras stay unlocked (``pose_locked=false``).
        Returns the camera ``sensor_id``.
        """
        from handheld.detection.pose import POSE_LOCKED, POSE_UNLOCKED

        display_name = name or sensor_id
        locked = POSE_UNLOCKED if pose_locked is None else bool(pose_locked)
        if locked not in (POSE_UNLOCKED, POSE_LOCKED):
            raise ValueError("pose_locked must be a boolean")
        # Prefer explicit resolution; otherwise use RealSense width/height carried
        # inside the intrinsics dict. Scenescape persists Cam.width/height from this
        # field (and can estimate from cx/cy when omitted — avoid that fallback).
        res = resolution
        if (
            res is None
            and intrinsics.get("width") is not None
            and intrinsics.get("height") is not None
        ):
            res = {"width": int(intrinsics["width"]), "height": int(intrinsics["height"])}
        payload = {
            "name": display_name,
            "sensor_id": sensor_id,
            "scene": scene_uid,
            "pose_locked": locked,
            "intrinsics": {
                "fx": float(intrinsics["fx"]),
                "fy": float(intrinsics["fy"]),
                "cx": float(intrinsics["cx"]),
                "cy": float(intrinsics["cy"]),
            },
            "transform_type": "euler",
            "translation": [0.0, 0.0, 0.0],
            "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
        }
        if res is not None:
            width, height = self._resolution_wh(res)
            payload["resolution"] = {"width": width, "height": height}

        for cam in self.list_cameras(scene_uid):
            if cam.get("uid") == sensor_id or cam.get("sensor_id") == sensor_id:
                if only_missing:
                    have_locked = self._camera_pose_locked(cam, default=False)
                    if have_locked != locked:
                        try:
                            self.ensure_camera_pose_locked(
                                scene_uid=scene_uid,
                                sensor_id=sensor_id,
                                pose_locked=locked,
                            )
                        except Exception as exc:
                            log.warning(
                                "Could not set pose_locked=%s for existing camera '%s': %s",
                                locked,
                                sensor_id,
                                exc,
                            )
                    else:
                        log.info(
                            "Camera '%s' already exists on scene %s — skipping update",
                            sensor_id,
                            scene_uid,
                        )
                    return sensor_id
                if self._camera_matches(cam, payload):
                    # Every camera save makes the manager broadcast cmd/database and the
                    # controller rebuild the scene; avoid it when nothing changed.
                    log.info("Camera '%s' on scene %s is up to date", sensor_id, scene_uid)
                    return sensor_id
                resp = self._session.post(
                    f"{self._base}/api/v1/camera/{sensor_id}",
                    json=payload,
                    timeout=self._http_timeout_s,
                )
                if resp.status_code not in (200, 201):
                    if resp.status_code == 500 and self._camera_present_on_scene(
                        scene_uid, sensor_id
                    ):
                        log.warning(
                            "Camera update returned 500 for '%s', but camera is present on "
                            "scene %s",
                            sensor_id,
                            scene_uid,
                        )
                        return sensor_id
                    raise RuntimeError(
                        f"Camera update failed ({resp.status_code}): {resp.text[:300]}"
                    )
                log.info("Updated camera '%s' on scene %s", sensor_id, scene_uid)
                return sensor_id

        resp = self._session.post(
            f"{self._base}/api/v1/camera",
            json=payload,
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            if resp.status_code == 500 and self._camera_present_on_scene(scene_uid, sensor_id):
                log.warning(
                    "Camera create returned 500 for '%s', but camera is present on scene %s",
                    sensor_id,
                    scene_uid,
                )
                return sensor_id
            # Camera may exist globally but be orphaned (no scene).  Reassign it.
            log.warning(
                "Camera create failed (%d) for '%s' — attempting reassignment to scene %s",
                resp.status_code,
                sensor_id,
                scene_uid,
            )
            resp2 = self._session.post(
                f"{self._base}/api/v1/camera/{sensor_id}",
                json=payload,
                timeout=self._http_timeout_s,
            )
            if resp2.status_code not in (200, 201):
                if resp2.status_code == 500 and self._camera_present_on_scene(scene_uid, sensor_id):
                    log.warning(
                        "Camera reassignment returned 500 for '%s', but camera is present on "
                        "scene %s",
                        sensor_id,
                        scene_uid,
                    )
                    return sensor_id
                raise RuntimeError(f"Camera create failed ({resp.status_code}): {resp.text[:300]}")
            log.info("Reassigned orphaned camera '%s' to scene %s", sensor_id, scene_uid)
            return sensor_id
        uid = resp.json().get("uid", sensor_id)
        log.info("Registered camera '%s' on scene %s", uid, scene_uid)
        return uid

    def update_camera_pose(
        self,
        *,
        scene_uid: str,
        sensor_id: str,
        translation: list[float],
        rotation_euler_deg: list[float],
        intrinsics: dict | None = None,
        pose_locked: bool | None = None,
    ) -> None:
        """!Push Euler pose into the manager camera record (durable calibration).

        Optional ``pose_locked`` selects whether MQTT observations may override the
        runtime pose (``False`` / unlocked) or only this calibration applies
        (``True`` / locked).
        """
        payload: dict = {
            "sensor_id": sensor_id,
            "scene": scene_uid,
            "transform_type": "euler",
            "translation": [float(v) for v in translation],
            "rotation": [float(v) for v in rotation_euler_deg],
            "scale": [1.0, 1.0, 1.0],
        }
        if pose_locked is not None:
            if not isinstance(pose_locked, bool):
                raise ValueError("pose_locked must be a boolean")
            payload["pose_locked"] = pose_locked
        if intrinsics is not None:
            payload["intrinsics"] = {
                "fx": float(intrinsics["fx"]),
                "fy": float(intrinsics["fy"]),
                "cx": float(intrinsics["cx"]),
                "cy": float(intrinsics["cy"]),
            }
            payload["resolution"] = {
                "width": int(intrinsics.get("width", 640)),
                "height": int(intrinsics.get("height", 480)),
            }

        resp = self._session.post(
            f"{self._base}/api/v1/camera/{sensor_id}",
            json=payload,
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Camera pose update failed ({resp.status_code}): {resp.text[:300]}")
        log.debug("Updated camera pose for %s on scene %s", sensor_id, scene_uid)

    def delete_camera(self, sensor_id: str, timeout: float | None = None) -> None:
        """!Remove *sensor_id* from the manager. A missing camera is success."""
        resp = self._session.delete(
            f"{self._base}/api/v1/camera/{sensor_id}",
            timeout=self._http_timeout_s if timeout is None else timeout,
        )
        if resp.status_code == 404:
            log.info("Camera '%s' is not on the manager", sensor_id)
            return
        if resp.status_code not in (200, 202, 204):
            raise RuntimeError(f"Camera delete failed ({resp.status_code}): {resp.text[:300]}")
        log.info("Removed camera '%s'", sensor_id)

    def register_ip_camera(
        self,
        *,
        scene_uid: str,
        sensor_id: str,
        command: str,
        camerachain: str = "retail",
        modelconfig: str = "model_config.json",
        name: str | None = None,
        only_missing: bool = True,
    ) -> None:
        """!Create-or-update a fixed IP camera and set its pipeline fields.

        The camera is created with an identity pose and default intrinsics if it
        does not already exist, then its pipeline fields (command, camerachain,
        modelconfig) are set, which triggers the Docker reconciler to start the
        DLS-PS container for this camera.

        @param scene_uid   UUID of the parent scene.
        @param sensor_id   Stable camera identifier (used as sensor_id in the DB).
        @param command     Stream URL (e.g. https://<username>:<password>@host/mjpg/video.cgi).
        @param camerachain Model chain alias (e.g. 'retail').
        @param modelconfig Filename of the model config JSON, default 'model_config.json'.
        @param name        Optional human-readable display name.
        """
        display_name = name or sensor_id
        # Step 1: ensure the camera record exists with basic intrinsics.
        default_intrinsics = {
            "fx": 1000.0,
            "fy": 1000.0,
            "cx": 960.0,
            "cy": 540.0,
            "width": 1920,
            "height": 1080,
        }
        existing = [
            c
            for c in self.list_cameras(scene_uid)
            if c.get("uid") == sensor_id or c.get("sensor_id") == sensor_id
        ]
        if not existing:
            # Start unlocked so a later calibrated REST pose can take effect
            # immediately; calibrate/link then locks the camera.
            from handheld.detection.pose import POSE_UNLOCKED

            payload = {
                "name": display_name,
                "sensor_id": sensor_id,
                "scene": scene_uid,
                "pose_locked": POSE_UNLOCKED,
                "intrinsics": {k: default_intrinsics[k] for k in ("fx", "fy", "cx", "cy")},
                "transform_type": "euler",
                "translation": [0.0, 0.0, 0.0],
                "rotation": [0.0, 0.0, 0.0],
                "scale": [1.0, 1.0, 1.0],
            }
            resp = self._session.post(
                f"{self._base}/api/v1/camera",
                json=payload,
                timeout=self._http_timeout_s,
            )
            if resp.status_code not in (200, 201):
                # Camera may exist globally but be orphaned — reassign to this scene.
                log.warning(
                    "IP camera create failed (%d) for '%s' — attempting reassignment to scene %s",
                    resp.status_code,
                    sensor_id,
                    scene_uid,
                )
                resp2 = self._session.post(
                    f"{self._base}/api/v1/camera/{sensor_id}",
                    json=payload,
                    timeout=self._http_timeout_s,
                )
                if resp2.status_code not in (200, 201):
                    raise RuntimeError(
                        f"IP camera create failed ({resp.status_code}): {resp.text[:300]}"
                    )
                log.info("Reassigned orphaned IP camera '%s' to scene %s", sensor_id, scene_uid)
            else:
                log.info("Created IP camera '%s' on scene %s", sensor_id, scene_uid)
        elif only_missing:
            existing_cam = existing[0]
            existing_scene = str(existing_cam.get("scene") or "")
            existing_cmd = str(existing_cam.get("command") or "")
            existing_chain = str(existing_cam.get("camerachain") or "")
            existing_model = str(existing_cam.get("modelconfig") or "")
            if (
                existing_scene == scene_uid
                and existing_cmd == str(command)
                and existing_chain == str(camerachain)
                and existing_model == str(modelconfig)
            ):
                log.info(
                    "IP camera '%s' already configured on scene %s — skipping update",
                    sensor_id,
                    scene_uid,
                )
                return

        # Step 2: set pipeline fields — triggers Docker reconciler.
        pipeline_payload = {
            "scene": scene_uid,
            "command": command,
            "camerachain": camerachain,
            "modelconfig": modelconfig,
        }
        resp = self._session.post(
            f"{self._base}/api/v1/camera/{sensor_id}",
            json=pipeline_payload,
            timeout=self._http_timeout_s,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"IP camera pipeline update failed ({resp.status_code}): {resp.text[:300]}"
            )
        log.info(
            "Set pipeline fields for IP camera '%s' (chain=%s command=%s)",
            sensor_id,
            camerachain,
            command,
        )

    def bootstrap_handheld_scene(
        self,
        *,
        scene_name: str,
        glb_path: str,
        camera_id: str,
        intrinsics: dict,
    ) -> str:
        """!Create/find scene, upload GLB, register camera. Returns scene UUID."""
        scene_uid = self.get_or_create_scene(scene_name)
        scene_uid = self.upload_map(scene_uid, glb_path, scene_name=scene_name)
        try:
            self.get_or_create_camera(
                scene_uid=scene_uid,
                sensor_id=camera_id,
                name=f"Handheld ({camera_id})",
                intrinsics=intrinsics,
                resolution={
                    "width": int(intrinsics["width"]),
                    "height": int(intrinsics["height"]),
                },
            )
        except Exception as exc:
            log.warning(
                "Scenescape camera registration failed for %s (map uploaded): %s",
                camera_id,
                exc,
            )
        return scene_uid
