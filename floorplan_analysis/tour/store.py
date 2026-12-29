"""Tours on disk, under two ids.

A survey has one id and it is the credential, which is fine for something one
visitor keeps to themselves. A tour is sent to strangers, so here there are two:
the **edit id**, which works like a draft's, and the **view id**, which is a hash
of it. The folder is named by the view id, so a public link finds its tour
directly — and no amount of staring at a public link gives the edit one back.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
from pathlib import Path

from .model import Tour

_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
_IMAGE = re.compile(r"[0-9a-f]{20}-(?:\d{3,5}|thumb)\.jpg")


def view_id_of(edit_id: str) -> str:
    digest = hashlib.sha256(b"fpa-tour-view:" + edit_id.encode()).digest()
    return base64.urlsafe_b64encode(digest)[:16].decode()


class TourStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def folder(self, view_id: str) -> Path:
        # Ids arrive in URLs, so nothing reaches the filesystem unchecked.
        if not _ID.fullmatch(view_id):
            raise ValueError("bad tour id")
        return self.root / view_id

    def create(self, tour: Tour | None = None, **fields) -> Tour:
        edit_id = secrets.token_urlsafe(16)
        tour = (
            tour.model_copy(update={"edit_id": edit_id, **fields})
            if tour else Tour(edit_id=edit_id, **fields)
        )
        self.save(tour)
        return tour

    def save(self, tour: Tour) -> None:
        folder = self.folder(view_id_of(tour.edit_id))
        folder.mkdir(parents=True, exist_ok=True)
        # Swapped in whole: a buyer's request must never read half a tour.
        partial = folder / f".tour-{secrets.token_hex(4)}.json"
        partial.write_text(
            json.dumps(tour.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(partial, folder / "tour.json")

    def by_view_id(self, view_id: str) -> Tour | None:
        try:
            path = self.folder(view_id) / "tour.json"
        except ValueError:
            return None
        if not path.is_file():
            return None
        return Tour.model_validate(json.loads(path.read_text(encoding="utf-8")))

    def by_edit_id(self, edit_id: str) -> Tour | None:
        return self.by_view_id(view_id_of(edit_id))

    def all(self) -> list[Tour]:
        """Every tour, newest first. For the operator, never for a page."""
        files = sorted(
            self.root.glob("*/tour.json"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        return [t for f in files if (t := self.by_view_id(f.parent.name))]

    def images(self, tour: Tour) -> Path:
        return self.folder(view_id_of(tour.edit_id)) / "img"

    def image(self, tour: Tour, name: str) -> Path | None:
        """One servable image. The kept `-source` files are not among them."""
        if not _IMAGE.fullmatch(name):
            return None
        path = self.images(tour) / name
        return path if path.is_file() else None

    def forget_image(self, tour: Tour, key: str) -> None:
        """Drop a photograph's files, unless another scene still shows it."""
        shown = {s.image for s in tour.scenes} | {p.image for p in tour.pictures}
        if re.fullmatch(r"[0-9a-f]{20}", key) and key not in shown:
            for path in self.images(tour).glob(f"{key}-*.jpg"):
                path.unlink(missing_ok=True)

    def delete(self, tour: Tour) -> None:
        shutil.rmtree(self.folder(view_id_of(tour.edit_id)), ignore_errors=True)
