# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Loads the ground-station backend (it expects its own folder as the working directory and sys.path entry)."""
import os
import sys
from functools import lru_cache

from . import repo

BACKEND = repo.GS / "backend"


@lru_cache(maxsize=1)
def load():
    """The backend's `main` module. Imported once; routes and constants are read from it."""
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    previous = os.getcwd()
    os.chdir(BACKEND)               # StaticFiles(directory="static") is resolved when the module is imported
    try:
        import main
        return main
    finally:
        os.chdir(previous)


def routes() -> list:
    """(path, set(methods), required query parameter names, all query parameter names) of every API route."""
    from fastapi.routing import APIRoute

    found = []
    for route in load().app.routes:
        if isinstance(route, APIRoute):
            query = route.dependant.query_params
            required = {q.name for q in query if (q.required if hasattr(q, "required") else q.field_info.is_required())}
            found.append((route.path, set(route.methods), required, {q.name for q in query}))
    return found
