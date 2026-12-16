<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

<!--hide_directive
```{eval-rst}
.. meta::
   :description: Access the Handheld User Documentation Assistant touch UI locally, in kiosk mode, through an SSH tunnel, or from another device, and review the secure configuration settings.
   :keywords: access, touch UI, kiosk launcher, SSH tunnel, BIND_ADDRESS, ALLOWED_HOSTS, secure configuration
```
hide_directive-->

# Access Application User Interface

The touch UI is served by NGINX at <http://127.0.0.1:8090/>. It is the only published port of
the application, and it binds to `127.0.0.1` by default, so it is not exposed on any external IP
address. Since the intended use is a single technician on a handheld device, the application
does not provide authentication or authorization.

| Service | URL | Notes |
| ------- | --- | ----- |
| Touch UI | <http://127.0.0.1:8090/> | Ask, Library, Settings, Benchmark, Prerequisites, Architecture, and Demo pages |
| REST API | <http://127.0.0.1:8090/api/v1> | Used by the UI; questions stream over Server-Sent Events |
| OpenAPI schema | <http://127.0.0.1:8090/api/openapi.json> | Machine-readable description of the API |

`make run` prints the URL. Set `HTTP_PORT` in `.env` to use another port.

## Kiosk Launcher

`make prereq` installs a **Handheld User Documentation Assistant** entry in the desktop application menu. The
launcher (`scripts/launch.sh`) starts the application if needed and opens the UI full screen in
kiosk mode, in Chromium, Chrome, or Edge, else Firefox. Leave kiosk mode with Alt+F4.

The UI is built for a landscape touch screen: large touch targets and no hover-only actions.
After deploying a new version, reload an already open browser tab once to load the updated UI.

## Remote Access Through an SSH Tunnel

To view the UI from a laptop, forward the port over SSH:

```bash
ssh -N -L 8090:127.0.0.1:8090 <user>@<device-address>
```

Then open <http://localhost:8090/> on the laptop.

> [!WARNING]
> The tunnel grants full, unauthenticated access to the application. Do not share the forwarded
> port (`ssh -g`, `GatewayPorts`) or forward it from a shared machine.

## Access From Another Device

To reach the application over the network without a tunnel, set `BIND_ADDRESS=0.0.0.0` in
`.env` and run `make restart`. Open it by IP address, or by a host name listed in
`ALLOWED_HOSTS`. The API rejects other host names to block DNS rebinding.

> [!WARNING]
> The application has no login and serves plain HTTP, so anyone who can reach the port can read
> the library and ask questions, and traffic is not encrypted. Exposing the port without
> an access control in front of it is outside the supported configuration. Bind to an external
> address only on a trusted network or behind an authenticating TLS proxy. See
> [Architecture: Security](./architecture.md#security) and [SECURITY.md](https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/blob/main/SECURITY.md).

## Secure Configuration

The defaults are the secure configuration. These settings in `.env` change the exposure:

| Setting | Default | Guidance |
| ------- | ------- | -------- |
| `BIND_ADDRESS` | `127.0.0.1` | Use `0.0.0.0` only on a trusted network or behind an access control. |
| `ALLOWED_HOSTS` | this device's host names | Host names, besides IP addresses and `localhost`, that the API accepts. Keep it to names you control. |
| `EPHEMERAL` | `0` | `1` keeps the library and database in RAM only; they are wiped on `make stop`. |
| `ALLOW_EXPERIMENTAL_PLACEMENTS` | `0` | Leave off in production. It offers model and device placements that are not validated. |

These properties are fixed by design:

- only NGINX publishes a port; the Backend, Chat Q&A Core, and the socket proxy are on internal
  networks;
- the socket proxy allows only inspect and restart of the Chat Q&A Core container;
- containers run as your user with all capabilities dropped and `no-new-privileges`;
- `.env` has mode 600, and `data/app` and `data/chatqna/index` have mode 700;
- Metrics Manager needs privileged access to read the platform counters, and has no published
  port.

See the [Operator Guide](./operator-guide.md) for a description of every page of the UI.
