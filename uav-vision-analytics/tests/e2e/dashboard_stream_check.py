# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Open the ground-station dashboard in a real browser and prove a camera's video is playing.

What a user does: open http://<ground station>:8080, connect the UAV's address, and watch the camera card. The card's
iframe is mediamtx's WebRTC viewer (the relay pulls the UAV's RTSP stream on demand), so the check passes only when the whole
chain works: pipeline -> nginx RTSP passthrough -> relay -> WebRTC -> a <video> that has a size and a moving clock.

    python3 dashboard_stream_check.py --dashboard http://10.0.0.5:8080 --uav-host 10.0.0.4 --camera uav-front-camera

Exit code 0 = playing, 1 = not playing, 2 = Playwright or its browser is not installed
(pip install playwright && playwright install --with-deps chromium).
"""

import argparse
import sys
import time

CONNECT_TIMEOUT_MS = 30_000
IFRAME_TIMEOUT_MS = 120_000
PLAY_TIMEOUT_S = 90


def run(dashboard, uav_host, camera, screenshot, headed=False):
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed, args=["--autoplay-policy=no-user-gesture-required"])
        page = browser.new_context(ignore_https_errors=True, viewport={"width": 1500, "height": 950}).new_page()
        try:
            page.goto(dashboard, wait_until="domcontentloaded", timeout=CONNECT_TIMEOUT_MS)
            connect = page.locator("#connect-host-input")
            try:
                connect.wait_for(state="visible", timeout=5_000)
                connect.fill(uav_host)
                page.locator("#connect-submit-btn").click()
            except PlaywrightTimeout:
                pass  # the dashboard already connected to VIZ_COMPANION_HOST
            iframe = page.locator(f'iframe.device-video-webrtc[src*="{camera}"]').first
            try:
                iframe.wait_for(state="attached", timeout=IFRAME_TIMEOUT_MS)
            except PlaywrightTimeout:
                return False, f"no camera card with a video player for {camera} appeared on the dashboard"
            deadline = time.time() + PLAY_TIMEOUT_S
            video, size = None, (0, 0)
            while time.time() < deadline:
                frame = iframe.element_handle().content_frame()  # None until the viewer page has loaded
                video = frame.query_selector("video") if frame else None
                if video:
                    size = tuple(video.evaluate("v => [v.videoWidth, v.videoHeight]"))
                    if size[0] > 0 and size[1] > 0:
                        break
                time.sleep(1)
            else:
                return False, f"the player for {camera} never received a picture (video size {size[0]}x{size[1]})"
            first = video.evaluate("v => v.currentTime")
            time.sleep(4)
            second = video.evaluate("v => v.currentTime")
            if not second > first:
                return False, f"the picture is frozen (currentTime {first:.2f} -> {second:.2f})"
            return True, f"{camera} plays on the dashboard at {size[0]}x{size[1]} (currentTime {first:.1f} -> {second:.1f})"
        finally:
            if screenshot:
                try:
                    page.screenshot(path=screenshot)
                except PlaywrightError as exc:
                    print(f"no screenshot: {exc}")
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dashboard", required=True, help="ground-station URL, e.g. http://10.0.0.5:8080")
    parser.add_argument("--uav-host", required=True, help="IP the UAV side (nginx) is published on")
    parser.add_argument("--camera", required=True, help="stream path of the camera, e.g. uav-front-camera")
    parser.add_argument("--screenshot", help="write a PNG of the dashboard here")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("Playwright is not installed: pip install playwright && playwright install --with-deps chromium")
        return 2
    try:
        ok, message = run(args.dashboard, args.uav_host, args.camera, args.screenshot, args.headed)
    except Exception as exc:  # a missing browser binary is the usual one
        if "Executable doesn't exist" in str(exc):
            print("The Playwright browser is not installed: playwright install --with-deps chromium")
            return 2
        raise
    print(message)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
