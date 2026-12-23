# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""VA-12: mavlink_listener.py, the script the telemetry-overlay guide tells users to run to discover the fields a vehicle sends."""
import importlib.util
import sys
import types

import pytest

from lib import repo


class Msg:
    def __init__(self, kind, **fields):
        self.kind, self.fields = kind, fields

    def get_type(self):
        return self.kind

    def to_dict(self):
        return {"mavpackettype": self.kind, **self.fields}


class Master:
    """A MAVLink connection that hands out the given messages, then behaves like Ctrl+C."""

    def __init__(self, messages):
        self.messages = list(messages)
        self.target_system, self.target_component = 1, 1

    def wait_heartbeat(self):
        pass

    def recv_match(self, blocking=True):
        if not self.messages:
            raise KeyboardInterrupt
        return self.messages.pop(0)


@pytest.fixture
def listener(monkeypatch):
    connections = []
    messages = []

    def connect(conn_str):
        connections.append(conn_str)
        return Master(messages)

    monkeypatch.setitem(sys.modules, "pymavlink", types.SimpleNamespace(mavutil=types.SimpleNamespace(mavlink_connection=connect)))
    monkeypatch.setitem(sys.modules, "pymavlink.mavutil", sys.modules["pymavlink"].mavutil)
    spec = importlib.util.spec_from_file_location("mavlink_listener", repo.VA / "scripts" / "mavlink_listener.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.connections, module.messages = connections, messages
    return module


def test_it_prints_every_message_and_announces_each_new_type_once(listener, capsys):
    listener.messages += [Msg("VFR_HUD", climb=1.5), Msg("VFR_HUD", climb=1.6), Msg("ATTITUDE", roll=0.1), None]
    listener.listen(14541, None, None)
    out = capsys.readouterr().out
    assert listener.connections == ["udpin:0.0.0.0:14541"]
    assert out.count("New message type: VFR_HUD") == 1 and out.count("New message type: ATTITUDE") == 1
    assert "[VFR_HUD] {'climb': 1.5}" in out and "[VFR_HUD] {'climb': 1.6}" in out
    assert "mavpackettype" not in out
    assert "Seen 2 message type(s): ['ATTITUDE', 'VFR_HUD']" in out


def test_a_filter_keeps_only_that_message_type(listener, capsys):
    listener.messages += [Msg("VFR_HUD", climb=1.5), Msg("ATTITUDE", roll=0.1)]
    listener.listen(14541, "VFR_HUD", None)
    out = capsys.readouterr().out
    assert "[VFR_HUD]" in out and "[ATTITUDE]" not in out and "filter=VFR_HUD" in out


def test_the_output_file_gets_the_same_lines(listener, tmp_path):
    log = tmp_path / "hud.txt"
    listener.messages += [Msg("VFR_HUD", climb=1.5)]
    listener.listen(14541, None, str(log))
    text = log.read_text()
    assert "New message type: VFR_HUD" in text and "[VFR_HUD] {'climb': 1.5}" in text


def test_the_default_port_is_the_one_the_overlay_reads(listener, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["mavlink_listener.py", "--filter", "VFR_HUD"])
    listener.main()
    assert listener.connections == ["udpin:0.0.0.0:14541"]
    assert "udp:0.0.0.0:14541" in (repo.VA / "gvapython" / "telemetry-overlay-pymavlink.py").read_text(), "the overlay reads another port"


def test_a_port_that_is_not_a_number_is_refused(listener, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["mavlink_listener.py", "--port", "abc"])
    with pytest.raises(SystemExit) as exit_info:
        listener.main()
    assert exit_info.value.code == 2
