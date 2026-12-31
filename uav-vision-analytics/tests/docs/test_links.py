# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Every link in the guides resolves, and no guide is left out of its index."""

import re
from functools import lru_cache
from pathlib import Path

import pytest

from lib import docs, repo

EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.I)


def _resolve(source: Path, target: str) -> Path:
    """The file a relative link of `source` points to (the source itself for a bare #anchor)."""
    path = target.split("#", 1)[0].split("?", 1)[0]
    if not path:
        return source
    return (source.parent / path).resolve()


@pytest.mark.parametrize("md", docs.guides(), ids=docs.relative)
def test_relative_links_and_anchors_resolve(md):
    broken = []
    for line, target in docs.links(repo.text(md)):
        if EXTERNAL.match(target) or target.startswith(("<", "{", "$")) or "<" in target:
            continue
        resolved = _resolve(md, target)
        anchor = target.split("#", 1)[1] if "#" in target else None
        if not resolved.exists():
            broken.append(f"line {line}: {target} does not exist")
        elif anchor and resolved.suffix == ".md" and anchor not in docs.file_anchors(resolved):
            broken.append(f"line {line}: {target} has no such heading in {docs.relative(resolved)}")
    assert not broken, "\n".join(broken)


@lru_cache(maxsize=1)
def _referenced_targets():
    """Every file a guide links to or lists in a toctree."""
    refs = set()
    for md in docs.md_files():
        text = repo.text(md)
        for _line, target in docs.links(text):
            if not EXTERNAL.match(target):
                refs.add(_resolve(md, target))
        for entry in re.findall(r"<(\.{0,2}/?[^<>\s]+\.md)>", text):
            refs.add(_resolve(md, entry))
    return refs


VA_GUIDE = docs.USER_GUIDE / "uav-vision-analytics"
# Index pages, each listing every page of the folder of the same name.
INDEXES = [VA_GUIDE / "how-to-customize.md", VA_GUIDE / "how-to-guides.md"]


@pytest.mark.parametrize("index", INDEXES, ids=lambda p: p.name)
def test_every_guide_is_listed_in_its_index_page(index):
    folder = index.with_suffix("")
    listed = {_resolve(index, t) for _l, t in docs.links(repo.text(index)) if not EXTERNAL.match(t)}
    missing = [docs.relative(p) for p in sorted(folder.rglob("*.md")) if p.resolve() not in listed]
    assert not missing, f"not linked from {docs.relative(index)}: {missing}"


def test_every_guide_page_is_linked_from_another_page():
    refs = _referenced_targets()
    orphans = [
        docs.relative(p)
        for p in sorted(docs.USER_GUIDE.rglob("*.md"))
        if p.resolve() not in refs and p.name != "index.md" and not repo.is_skipped(p) and not docs.is_foreign(p)
    ]
    assert not orphans, f"no page links to: {orphans}"


@pytest.mark.parametrize("component", repo.COMPONENTS)
def test_the_readme_points_to_the_guides(component):
    assert re.search(r"docs/|user-guide|\.md\)", repo.text(repo.COMPONENTS[component] / "README.md")), "the README links to no guide"
