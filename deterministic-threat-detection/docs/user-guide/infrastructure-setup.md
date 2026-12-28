<!--hide_directive
```{eval-rst}
.. meta::
   :description: Prepare the target system and install the infrastructure software for Deterministic Threat Detection.
   :keywords: infrastructure setup, Ubuntu 24.04, Time-Sensitive Networking, TSN, installation
```
hide_directive-->

# Infrastructure Setup

To set up the infrastructure for Deterministic Threat Detection, first, prepare
the target system and install the software, as described in the steps below:

1. Ensure that the host, TSN, and switch meet the
   [minimum requirements](./infrastructure/system-requirements.md).
2. Deploy a clean Ubuntu 24.04 OS instance.
3. Install curl.
4. [Install infrastructure software](./infrastructure/installation-on-ubuntu.md).

Finally, after the software is installed, use
[Get Started](./deterministic-threat-detection/get-started.md) to learn how to
deploy Deterministic Threat Detection application.

<!--hide_directive
:::{toctree}
:hidden:

System Requirements <./infrastructure/system-requirements.md>
Installation on Ubuntu <./infrastructure/installation-on-ubuntu.md>

:::
hide_directive-->
