# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in the Handheld User Documentation Assistant, please report it responsibly.

**Do not** open a public issue or pull request for a security vulnerability.

### How to Report

Use the repository's private vulnerability reporting: open the repository's **Security** tab, choose **Advisories**, then **Report a vulnerability**. Reports stay private to the maintainers until a fix is released.

### What to Include

- Description of the vulnerability and the affected component (`backend`, `ui`/nginx, `socket-proxy`, `chatqna` image, scripts)
- Steps to reproduce, with the application version and whether `BIND_ADDRESS` was changed from the default
- Potential impact
- Suggested fix, if any

Do not attach real user documents. Use synthetic samples.

### Response Timeline

- **Acknowledgment:** within 3 business days
- **Initial assessment:** within 10 business days
- **Fix or mitigation:** depends on severity (Critical: 7 days, High: 30 days, Medium: 90 days)

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.1.x (latest) | Yes |
| Older | No (upgrade recommended) |

## Security Update Process

Security fixes ship in regular releases. Critical issues may trigger an out-of-band release.

## Scope

This policy covers the code and configuration in this repository: the FastAPI backend, the UI and nginx configuration, the Docker socket proxy, the Dockerfiles and compose files, and the host scripts.

Third-party components (base images, Python and npm packages, `chatqna-core`, `metrics-manager`, models) are tracked through automated scanning and an SBOM. Report vulnerabilities in those components to their upstream projects, and tell us if our pinned version is affected.

### Deployment assumptions

The application has no user accounts or authentication and is designed for a single-user, offline device. It binds to `127.0.0.1` by default. Exposing it on another interface (`BIND_ADDRESS`) without an additional access control in front of it is outside the supported configuration.

## Disclosure Policy

We follow [coordinated vulnerability disclosure](https://vuls.cert.org/confluence/display/Wiki/Coordinated+Vulnerability+Disclosure+Guidance). We ask for a 90-day window from report to public disclosure.
