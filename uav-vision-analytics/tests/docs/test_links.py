# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""DC-01, DC-12: every link in the guides resolves, and no guide is left out of its index."""
import os
import re
from pathlib import Path

import pytest

from lib import docs, repo

DOCS = docs.md_files(repo.VA, repo.GS)
IDS = [docs.relative(p) for p in DOCS]
# Guides of other products are left out here, not skipped at run time.
GUIDES = [p for p in DOCS if not docs.is_foreign(p)]
GUIDE_IDS = [docs.relative(p) for p in GUIDES]
EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.I)


def _resolve(source: Path, target: str):
    path = target.split("#", 1)[0].split("?", 1)[0]
    if not path:
        return source
    return (source.parent / path).resolve()


@pytest.mark.parametrize("md", GUIDES, ids=GUIDE_IDS)
def test_relative_links_and_anchors_resolve(md):
    text = md.read_text(encoding="utf-8")
    broken = []
    for line, target in docs.links(text):
        if EXTERNAL.match(target) or target.startswith(("<", "{", "$")) or "<" in target:
            continue
        resolved = _resolve(md, target)
        anchor = target.split("#", 1)[1] if "#" in target else None
        if not resolved.exists():
            broken.append(f"line {line}: {target} does not exist")
            continue
        if anchor and resolved.suffix == ".md":
            if anchor not in docs.anchors(resolved.read_text(encoding="utf-8")):
                broken.append(f"line {line}: {target} has no such heading in {docs.relative(resolved)}")
    assert not broken, "\n".join(broken)


def _referenced_targets():
    """Every file a guide links to or lists in a toctree."""
    refs = set()
    for md in DOCS:
        text = md.read_text(encoding="utf-8")
        for _line, target in docs.links(text):
            if not EXTERNAL.match(target):
                refs.add(_resolve(md, target))
        for entry in re.findall(r"<(\.{0,2}/?[^<>\s]+\.md)>", text):
            refs.add(_resolve(md, entry))
    return refs


INDEXES = [
    (repo.VA / "docs/user-guide/uav-vision-analytics/how-to-customize.md", repo.VA / "docs/user-guide/uav-vision-analytics/how-to-customize"),
    (repo.VA / "docs/user-guide/uav-vision-analytics/how-to-guides.md", repo.VA / "docs/user-guide/uav-vision-analytics/how-to-guides"),
]


@pytest.mark.parametrize("index,folder", INDEXES, ids=[i.name for i, _ in INDEXES])
def test_every_guide_is_listed_in_its_index_page(index, folder):
    text = index.read_text(encoding="utf-8")
    listed = {_resolve(index, t) for _l, t in docs.links(text) if not EXTERNAL.match(t)}
    missing = [docs.relative(p) for p in sorted(folder.rglob("*.md")) if p.resolve() not in listed]
    assert not missing, f"not linked from {docs.relative(index)}: {missing}"


@pytest.mark.parametrize("component,root", [("va", repo.VA / "docs/user-guide"), ("gs", repo.VA / "docs/user-guide/uav-ground-station")])
def test_no_orphan_guide_pages(component, root):
    refs = _referenced_targets()
    orphans = [docs.relative(p) for p in sorted(root.rglob("*.md"))
               if p.resolve() not in refs and p.name not in ("index.md",) and not repo.is_skipped(p) and not docs.is_foreign(p)]
    assert not orphans, f"no page links to: {orphans}"


def test_each_component_readme_points_to_its_guides():
    for component in (repo.VA, repo.GS):
        text = (component / "README.md").read_text(encoding="utf-8")
        assert re.search(r"docs/|user-guide|\.md\)", text), f"{component.name}/README.md links to no guide"
