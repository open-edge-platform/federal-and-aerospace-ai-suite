# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import ssl
from unittest.mock import Mock

import pytest

from handheld.detection import config
from handheld.sensor_agent import mqtt_agent


@pytest.mark.parametrize("settings", [{}, {"broker_port": 1883}, {"broker_port": 443}])
def test_app_defaults_to_unverified_wss(monkeypatch, settings):
  import handheld.map_manager.scenescape_config as scenescape_config

  monkeypatch.setattr(config, "_load_scenescape_tls_defaults", lambda: {"url": "https://manager.invalid"})
  monkeypatch.setattr(
    scenescape_config, "load_scenescape_config",
    lambda: {"url": "https://manager.invalid"},
  )
  cfg = config._merge_defaults({"mqtt": settings})
  assert config.resolve_mqtt_settings(cfg) == ("manager.invalid", 443, False)
  assert config.resolve_mqtt_options(cfg) == {"transport": "websockets", "websocket_path": "/mqtt"}


def test_explicit_tcp_preserves_port_and_tls(monkeypatch):
  monkeypatch.setattr(config, "_load_scenescape_tls_defaults", lambda: {})
  cfg = config._merge_defaults({"mqtt": {
    "broker_host": "manager.invalid", "transport": "tcp", "skip_tls": True,
  }})
  assert config.resolve_mqtt_settings(cfg) == ("manager.invalid", 1883, False)
  assert config.resolve_mqtt_options(cfg)["transport"] == "tcp"


def _stub_paho(monkeypatch, *, mqtt_err_success=0):
  """!Provide a fake paho client module so tests run without the package."""
  client = Mock()
  client.connect.return_value = mqtt_err_success
  factory = Mock(return_value=client)
  mod = Mock()
  mod.Client = factory
  mod.CallbackAPIVersion = Mock(VERSION2="VERSION2")
  mod.MQTT_ERR_SUCCESS = mqtt_err_success
  mod.MQTT_LOG_ERR = 8
  monkeypatch.setattr(mqtt_agent, "_mqtt_mod", mod)
  return client, factory


def test_paho_connects_with_websockets_and_no_cert_verification(monkeypatch):
  client, factory = _stub_paho(monkeypatch)
  agent = mqtt_agent.MqttAgent("manager.invalid", 443, transport="websockets", websocket_path="/mqtt")
  monkeypatch.setattr(agent, "wait_connected", lambda timeout: True)
  agent.connect()
  assert factory.call_args.kwargs["transport"] == "websockets"
  client.ws_set_options.assert_called_once_with(path="/mqtt")
  client.tls_set.assert_called_once_with(cert_reqs=ssl.CERT_NONE)
  client.tls_insecure_set.assert_called_once_with(True)
  client.connect.assert_called_once_with("manager.invalid", 443, keepalive=60)


def test_direct_tcp_client_keeps_existing_behavior(monkeypatch):
  _client, factory = _stub_paho(monkeypatch)
  mqtt_agent.MqttAgent("manager.invalid")
  assert factory.call_args.kwargs["transport"] == "tcp"
  _client.ws_set_options.assert_not_called()