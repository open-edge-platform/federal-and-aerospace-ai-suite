# Handheld User Documentation Assistant Contributor Guide

The following are guidelines for contributing to the Handheld User Documentation Assistant,
including the code of conduct, submitting issues, and contributing code.

## Table of Contents

- [Code of Conduct](#code-of-conduct)
- [Security](#security)
- [Get Started](#get-started)
- [How to Contribute](#how-to-contribute)
- [Development Guidelines](#development-guidelines)
- [Sign Your Work](#sign-your-work)
- [License](#license)

## Code of Conduct

This project and everyone participating in it are governed by the
[Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to adhere to it.

## Security

Read the [Security Policy](SECURITY.md). Do not report vulnerabilities in public issues.

## Get Started

Clone the repository and follow the [README](README.md) and the
[User Guide](docs/user-guide/index.md).

## How to Contribute

### Contribute Code Changes

Choose an issue from the repository's GitHub Issues and open a pull request that addresses it.

> [!NOTE]
> Check that the change has not been implemented already before you start working on it.

### Improve Documentation

Review the [User Guide](docs/user-guide/index.md) and send feedback or a pull request. Mistakes,
unclear text and missing information are all worth reporting.

### Report Bugs

Open an issue in GitHub Issues with:

- a clear and descriptive title;
- a description of the issue and the steps to reproduce it;
- the expected and the actual behavior;
- the output of `make check` and relevant `make logs` lines (they contain no document text);
- your environment: device, OS, kernel, GPU/NPU drivers, and the models and devices selected in
  Settings.

Do not attach real user documents. Use synthetic or public-domain samples.

### Suggest Enhancements

Check whether GitHub Issues already has a similar suggestion. If not, open an issue with a clear
title, a description of the enhancement, use cases and any references.

### Submit Pull Requests

- Fork the repository and create your branch from `main`.
- Follow the [Development Guidelines](#development-guidelines) and the rules in
  [AGENTS.md](AGENTS.md).
- Test your changes (`make test`; for UI changes also `make test-ui-layout`).
- Update the documentation in `docs/user-guide/` when behavior changes.
- Submit the pull request with a description of the change and links to related issues.

Maintainers review pull requests as soon as possible. A change is merged once the automatic tests
pass and the maintainers approve it.

## Development Guidelines

### Coding Standards

- Follow the existing style of each language (Python, TypeScript, shell).
- Use meaningful names. Write comments only where the code cannot explain itself.
- Keep the architecture boundaries, pins and privacy rules in [AGENTS.md](AGENTS.md).
- Use only approved models (see [Models](docs/user-guide/models.md)).

### Commit Messages

- Use the present tense ("Add feature", not "Added feature").
- Capitalize the first letter.
- Keep the subject line concise, ideally under 50 characters.

### Testing

- Write unit tests for new and changed code (backend: pytest; UI: vitest and Playwright).
- Run `make test` locally before you submit a pull request.
- Report performance numbers with the hardware, models, devices and precision used (see
  [Benchmarks](docs/user-guide/benchmarks.md)).

## Sign Your Work

Please use the sign-off line at the end of the patch. Your signature certifies that you wrote
the patch or otherwise have the right to pass it on as an open-source patch. The rules are
simple: if you can certify the below (from developercertificate.org):

```text
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.
660 York Street, Suite 102,
San Francisco, CA 94110 USA

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.

Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```

Then add a line to every git commit message:

```text
Signed-off-by: Your Name <your.name@email.com>
```

Use your real name (no pseudonyms or anonymous contributions).

If you set your `user.name` and `user.email` git configs, you can sign your commit automatically
with `git commit -s`.

## License

By contributing to this project, you agree that your contributions will be licensed under the
[Apache 2.0](LICENSE) license of the repository.
