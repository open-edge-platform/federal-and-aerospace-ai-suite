# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""What the ground-station guide says about its containers is what the compose files start."""

import re

from lib import docs, repo

GUIDE = docs.GS_GUIDE / "get-started.md"


def test_the_number_of_vss_containers_in_the_guide_is_the_number_in_the_compose_file():
    named = {n for n in repo.container_names(repo.GS / "docker-compose-vss.yml") if n.startswith("uav-gs-vss-")}
    claimed = {int(n) for n in re.findall(r"\b(\d+) `?uav-gs-vss-", repo.text(GUIDE))}
    assert claimed == {len(named)}, f"guide says {claimed}, compose has {len(named)}: {sorted(named)}"


def test_every_container_name_the_guide_mentions_exists_in_a_compose_file():
    """A name ending in '-' is a prefix (uav-gs-vss-), not a container."""
    known = repo.container_names(*(repo.GS / name for name in repo.COMPOSE_FILES["gs"]))
    mentioned = set(re.findall(r"`(uav-gs-[a-z-]+)`", repo.text(GUIDE)))
    unknown = sorted(n for n in mentioned - known if not n.endswith("-"))
    assert not unknown, f"no compose file starts {unknown}"
