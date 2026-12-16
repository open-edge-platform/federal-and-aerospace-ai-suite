# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Serve the browser UI and production QWebChannel bridge without a Qt window."""

import json
import logging
import os
import sys
import threading

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Slot
from PySide6.QtNetwork import QHostAddress
from PySide6.QtWebChannel import QWebChannel, QWebChannelAbstractTransport
from PySide6.QtWebSockets import QWebSocketServer
from PySide6.QtWidgets import QApplication

from handheld.main import _create_file_server, _install_ctrl_c
from handheld.ui.api_support import HeadlessBridge

log = logging.getLogger(__name__)

BIND_HOST = "127.0.0.1"  # change to "0.0.0.0" to listen on all interfaces
HTTP_PORT = 0  # change to a specific port if needed (currently random)
WEBSOCKET_PORT = 0  # change to a specific port if needed (currently random)


class _WebSocketTransport(QWebChannelAbstractTransport):
    def __init__(self, websocket):
        super().__init__(websocket)
        self._websocket = websocket
        self._closed = False
        websocket.textMessageReceived.connect(self._receive_message)
        websocket.disconnected.connect(self.close)

    def sendMessage(self, message):
        websocket = self._websocket
        if self._closed or websocket is None:
            return
        try:
            if websocket.isValid():
                websocket.sendTextMessage(json.dumps(message, separators=(",", ":")))
        except RuntimeError:
            self.close()

    def close(self):
        self._closed = True
        self._websocket = None

    @Slot(str)
    def _receive_message(self, message):
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            log.warning("Ignoring malformed QWebChannel message")
            return
        if isinstance(payload, dict):
            self.messageReceived.emit(payload, self)


class _ApiBridge(HeadlessBridge):
    @Slot()
    def linkScene(self):
        self._unavailable(
            "Linking a manager from the session view; edit the scene in the gallery instead"
        )

    @Slot()
    def startPairingScan(self):
        self._unavailable("Camera-based QR scanning")


def main():
    logging.basicConfig(level=logging.INFO)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    keepalive = _install_ctrl_c(app)

    from handheld.map_manager import get_manager

    manager = get_manager()
    bridge = _ApiBridge(manager)

    websocket_server = QWebSocketServer(
        "Scenescape Handheld API",
        QWebSocketServer.SslMode.NonSecureMode,
    )
    if not websocket_server.listen(QHostAddress(BIND_HOST), WEBSOCKET_PORT):
        raise RuntimeError(f"Cannot listen for API WebSockets on {BIND_HOST}")

    def connect_websocket_clients():
        while websocket_server.hasPendingConnections():
            websocket = websocket_server.nextPendingConnection()
            transport = _WebSocketTransport(websocket)
            channel = QWebChannel(websocket)
            channel.registerObject("backend", bridge)
            channel.connectTo(transport)

            def disconnect_websocket():
                channel.disconnectFrom(transport)
                transport.close()
                try:
                    websocket.deleteLater()
                except RuntimeError:
                    pass

            websocket.disconnected.connect(disconnect_websocket)

    websocket_server.newConnection.connect(connect_websocket_clients)
    http_server = _create_file_server(
        host=BIND_HOST,
        port=HTTP_PORT,
        rosbridge_enabled=False,
        webchannel_port=websocket_server.serverPort(),
    )

    def authenticate_origin(authenticator):
        authenticator.setAllowed(True)

    websocket_server.originAuthenticationRequired.connect(authenticate_origin)
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()
    url = f"http://{BIND_HOST}:{http_server.server_port}/index.html"
    print(f"Open in a web browser: {url}", flush=True)

    try:
        return app.exec()
    finally:
        keepalive.stop()
        bridge.prepare_shutdown()
        websocket_server.close()
        http_server.shutdown()
        http_server.server_close()
        http_thread.join(timeout=3)


if __name__ == "__main__":
    raise SystemExit(main())
