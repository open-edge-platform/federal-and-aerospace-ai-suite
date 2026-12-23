# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""DOC-09: what the ground-station guide says about its containers is what the compose files start (cases 39, 87)."""
import re

from lib import repo

GUIDE = repo.VA / "docs/user-guide/uav-ground-station/get-started.md"
VSS_COMPOSE = repo.GS / "docker-compose-vss.yml"


def test_the_number_of_vss_containers_in_the_guide_is_the_number_in_the_compose_file():
    services = repo.compose_services(VSS_COMPOSE)
    named = {spec.get("container_name") for spec in services.values() if str(spec.get("container_name", "")).startswith("uav-gs-vss-")}
    claimed = {int(n) for n in re.findall(r"\b(\d+) `?uav-gs-vss-", GUIDE.read_text(encoding="utf-8"))}
    assert claimed == {len(named)}, f"guide says {claimed}, compose has {len(named)}: {sorted(named)}"


def test_every_container_name_the_guide_mentions_exists_in_a_compose_file():
    known = set()
    for compose in repo.GS.glob("docker-compose*.yml"):
        known |= {spec.get("container_name") for spec in repo.compose_services(compose).values()}
    mentioned = set(re.findall(r"`(uav-gs-[a-z-]+)`", GUIDE.read_text(encoding="utf-8")))
    unknown = {n for n in mentioned if n not in known and not n.endswith("-")}
    assert not unknown, unknown
