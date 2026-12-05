#!/usr/bin/env python3
"""Add cards from CSV files to an AnkiWeb account.

Flow:
  1. Log in to AnkiWeb with ANKIWEB_USER / ANKIWEB_PASS.
  2. Create an empty local collection and fully *download* the account's
     collection into it (this script never does a full upload, so it cannot
     overwrite what is on AnkiWeb).
  3. Add the notes from the given CSV files. Each note gets a GUID derived from
     deck + note type + first field, so running the same file twice does not
     create duplicates.
  4. Do a normal (incremental) sync, which uploads only the new notes.

CSV format (header row required, UTF-8):
  deck,front,back,tags,type
    deck  - deck name, "::" for subdecks (created if missing)
    front - front side / cloze text (HTML allowed)
    back  - back side / "Back Extra" for cloze (optional)
    tags  - space-separated tags (optional)
    type  - basic (default) | reverse | typing | cloze (optional)
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from anki import sync_pb2
from anki.collection import Collection
from anki.stdmodels import StockNotetypeKind, _get_stock_notetype

ChangesRequired = sync_pb2.SyncCollectionResponse.ChangesRequired

# card type -> (note type name, stock kind used if the note type is missing)
NOTE_TYPES = {
    "basic": ("Basic", StockNotetypeKind.KIND_BASIC),
    "reverse": ("Basic (and reversed card)", StockNotetypeKind.KIND_BASIC_AND_REVERSED),
    "typing": ("Basic (type in the answer)", StockNotetypeKind.KIND_BASIC_TYPING),
    "cloze": ("Cloze", StockNotetypeKind.KIND_CLOZE),
}
DEFAULT_TAG = "ankiweb-proxy"


@dataclass
class Card:
    source: str
    line: int
    deck: str
    front: str
    back: str = ""
    tags: list[str] = field(default_factory=list)
    type: str = "basic"

    @property
    def guid(self) -> str:
        key = f"{self.deck}\x1f{self.type}\x1f{self.front}".encode()
        return "awp" + hashlib.sha256(key).hexdigest()[:20]


def read_cards(paths: list[Path], default_deck: str) -> list[Card]:
    cards: list[Card] = []
    errors: list[str] = []
    for path in paths:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or "front" not in reader.fieldnames:
                errors.append(f"{path}: header row with at least a 'front' column is required")
                continue
            for row in reader:
                line = reader.line_num
                get = lambda k: (row.get(k) or "").strip()  # noqa: E731
                front, ctype = get("front"), (get("type") or "basic").lower()
                if not front:
                    errors.append(f"{path}:{line}: empty 'front'")
                    continue
                if ctype not in NOTE_TYPES:
                    errors.append(f"{path}:{line}: unknown type {ctype!r} (use {', '.join(NOTE_TYPES)})")
                    continue
                if ctype == "cloze" and "{{c" not in front:
                    errors.append(f"{path}:{line}: cloze card needs {{{{c1::...}}}} in 'front'")
                    continue
                cards.append(
                    Card(
                        source=str(path),
                        line=line,
                        deck=get("deck") or default_deck,
                        front=front,
                        back=get("back"),
                        tags=get("tags").split(),
                        type=ctype,
                    )
                )
    if errors:
        raise SystemExit("Invalid card files:\n  " + "\n  ".join(errors))
    return cards


def notetype_for(col: Collection, ctype: str) -> dict:
    name, kind = NOTE_TYPES[ctype]
    nt = col.models.by_name(name)
    if nt is None:
        print(f"Note type {name!r} not found, creating it")
        nt = _get_stock_notetype(col, kind)
        nt["name"] = name
        col.models.add_dict(nt)
        nt = col.models.by_name(name)
    return nt


def add_cards(col: Collection, cards: list[Card]) -> tuple[int, int]:
    added = skipped = 0
    for card in cards:
        if col.db.scalar("select id from notes where guid = ?", card.guid):
            print(f"  skip (already in collection): {card.source}:{card.line} {card.front[:60]!r}")
            skipped += 1
            continue
        nt = notetype_for(col, card.type)
        note = col.new_note(nt)
        note.guid = card.guid
        note.fields[0] = card.front
        if len(note.fields) > 1:
            note.fields[1] = card.back
        note.tags = [*card.tags, DEFAULT_TAG]
        deck_id = col.decks.id(card.deck, create=True)
        col.add_note(note, deck_id)
        print(f"  add  [{card.deck}] {card.front[:60]!r}")
        added += 1
    return added, skipped


def sync(col: Collection, auth, *, allow_full_download: bool):
    out = col.sync_collection(auth, sync_media=False)
    if out.new_endpoint:
        auth.endpoint = out.new_endpoint
    if out.server_message:
        print(f"AnkiWeb says: {out.server_message}")
    req = out.required
    if req in (ChangesRequired.NO_CHANGES, ChangesRequired.NORMAL_SYNC):
        return
    if req in (ChangesRequired.FULL_DOWNLOAD, ChangesRequired.FULL_SYNC) and allow_full_download:
        print("Downloading collection from AnkiWeb...")
        col.close_for_full_sync()
        col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=False)
        col.reopen(after_full_sync=True)
        return
    if req == ChangesRequired.FULL_UPLOAD:
        raise SystemExit(
            "AnkiWeb has no collection yet (it asked for a full upload). "
            "Sync once from an Anki app first; this tool never uploads a whole collection."
        )
    raise SystemExit(
        f"AnkiWeb requested a full sync ({ChangesRequired.Name(req)}) after cards were added. "
        "Nothing was uploaded. Sync your Anki apps, then re-run."
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path, help="CSV files with cards")
    ap.add_argument("--default-deck", default="Default", help="deck for rows without a 'deck' value")
    ap.add_argument("--check", action="store_true", help="only validate the files, do not contact AnkiWeb")
    ap.add_argument("--dry-run", action="store_true", help="download and add cards locally, but do not upload")
    args = ap.parse_args()

    cards = read_cards(args.files, args.default_deck)
    print(f"Read {len(cards)} card(s) from {len(args.files)} file(s)")
    if args.check:
        return

    user, password = os.environ.get("ANKIWEB_USER"), os.environ.get("ANKIWEB_PASS")
    if not user or not password:
        raise SystemExit("ANKIWEB_USER and ANKIWEB_PASS must be set")

    with tempfile.TemporaryDirectory() as tmp:
        col = Collection(str(Path(tmp) / "collection.anki2"))
        try:
            print("Logging in to AnkiWeb...")
            auth = col.sync_login(username=user, password=password, endpoint=None)
            sync(col, auth, allow_full_download=True)
            print(f"Collection has {col.note_count()} note(s)")

            added, skipped = add_cards(col, cards)
            print(f"Added {added}, skipped {skipped} duplicate(s)")
            if added and not args.dry_run:
                print("Uploading changes to AnkiWeb...")
                sync(col, auth, allow_full_download=False)
                print("Done. Sync your Anki apps to see the new cards.")
            elif args.dry_run:
                print("Dry run: nothing uploaded")
        finally:
            col.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
