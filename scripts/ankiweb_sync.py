#!/usr/bin/env python3
"""Add notes from CSV or JSON files to an AnkiWeb account.

Flow:
  1. Log in to AnkiWeb with ANKIWEB_USER / ANKIWEB_PASS.
  2. Create an empty local collection and fully *download* the account's
     collection into it (this script never does a full upload, so it cannot
     overwrite what is on AnkiWeb).
  3. Add the notes from the given files. Notes that already exist are skipped
     (same note type and equal fields, e.g. same word and gloss).
  4. Do a normal (incremental) sync, which uploads only the new notes.

File formats are documented in README.md:
  *.csv   simple cards: deck,front,back,tags,type (basic|reverse|typing|cloze)
  *.json  any note type, fields given by name:
          {"deck": "Eesti", "notes": [{"type": "sõna", "sona": "...", ...}]}
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from anki import sync_pb2
from anki.collection import Collection
from anki.notes import Note as AnkiNote
from anki.stdmodels import StockNotetypeKind, _get_stock_notetype

try:
    from enrich import ENRICHERS
except ImportError:  # estnltk not installed: computed fields stay empty
    ENRICHERS = {}

ChangesRequired = sync_pb2.SyncCollectionResponse.ChangesRequired

# CSV "type" -> (note type name, stock kind used if that note type is missing)
CSV_TYPES = {
    "basic": ("Basic", StockNotetypeKind.KIND_BASIC),
    "reverse": ("Basic (and reversed card)", StockNotetypeKind.KIND_BASIC_AND_REVERSED),
    "typing": ("Basic (type in the answer)", StockNotetypeKind.KIND_BASIC_TYPING),
    "cloze": ("Cloze", StockNotetypeKind.KIND_CLOZE),
}
JSON_RESERVED = {"type", "deck", "tags"}
DEFAULT_TAG = "ankiweb-proxy"


@dataclass
class Note:
    where: str  # "file:line" or "file#index", for messages
    deck: str
    notetype: str
    # CSV: positional values. JSON: {field name as written in the file: value}.
    fields: list[str] | dict[str, str]
    tags: list[str] = field(default_factory=list)
    stock: int | None = None  # create this stock note type if `notetype` is missing

    def label(self) -> str:
        first = self.fields[0] if isinstance(self.fields, list) else next(iter(self.fields.values()), "")
        return f"[{self.deck}] {self.notetype}: {first[:60]!r}"


def norm(name: str) -> str:
    """Field-name key: no accents, no case, letters/digits only (sona == Sõna)."""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^0-9a-z]", "", s.lower())


def to_text(value) -> str:
    if value is None or value is False:
        return ""
    if value is True:
        return "1"
    if isinstance(value, (int, float, str)):
        return str(value).strip()
    raise ValueError(f"unsupported value {value!r} (use text, numbers or true/false)")


# --------------------------------------------------------------------------- reading


def read_csv(path: Path, default_deck: str, errors: list[str]) -> list[Note]:
    notes: list[Note] = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or "front" not in reader.fieldnames:
            errors.append(f"{path}: header row with at least a 'front' column is required")
            return notes
        for row in reader:
            where = f"{path}:{reader.line_num}"
            get = lambda k: (row.get(k) or "").strip()  # noqa: E731
            front, ctype = get("front"), (get("type") or "basic").lower()
            if not front:
                errors.append(f"{where}: empty 'front'")
                continue
            if ctype not in CSV_TYPES:
                errors.append(f"{where}: unknown type {ctype!r} (use {', '.join(CSV_TYPES)})")
                continue
            if ctype == "cloze" and "{{c" not in front:
                errors.append(f"{where}: cloze card needs {{{{c1::...}}}} in 'front'")
                continue
            name, stock = CSV_TYPES[ctype]
            notes.append(
                Note(where, get("deck") or default_deck, name, [front, get("back")], get("tags").split(), stock)
            )
    return notes


def read_json(path: Path, default_deck: str, errors: list[str]) -> list[Note]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        errors.append(f"{path}: invalid JSON: {e}")
        return []
    if isinstance(data, list):
        data = {"notes": data}
    if not isinstance(data, dict) or not isinstance(data.get("notes"), list):
        errors.append(f'{path}: expected {{"deck": ..., "notes": [...]}}')
        return []
    file_deck = data.get("deck") or default_deck
    notes: list[Note] = []
    for i, raw in enumerate(data["notes"]):
        where = f"{path}#{i}"
        if not isinstance(raw, dict) or not raw.get("type"):
            errors.append(f"{where}: each note needs a 'type' (the note type name)")
            continue
        tags = raw.get("tags") or []
        if isinstance(tags, str):
            tags = tags.split()
        try:
            fields = {k: to_text(v) for k, v in raw.items() if k not in JSON_RESERVED}
        except ValueError as e:
            errors.append(f"{where}: {e}")
            continue
        if not any(fields.values()):
            errors.append(f"{where}: all fields are empty")
            continue
        notes.append(Note(where, raw.get("deck") or file_deck, str(raw["type"]), fields, [str(t) for t in tags]))
    return notes


def read_notes(paths: list[Path], default_deck: str) -> list[Note]:
    notes: list[Note] = []
    errors: list[str] = []
    for path in paths:
        if path.suffix.lower() == ".json":
            notes += read_json(path, default_deck, errors)
        elif path.suffix.lower() == ".csv":
            notes += read_csv(path, default_deck, errors)
        else:
            errors.append(f"{path}: only .csv and .json files are supported")
    if errors:
        raise SystemExit("Invalid card files:\n  " + "\n  ".join(errors))
    return notes


# --------------------------------------------------------------------------- collection


def print_notetypes(col: Collection) -> None:
    print("Note types in this collection (name: fields):")
    for nt in sorted(col.models.all(), key=lambda m: m["name"].lower()):
        print(f"  {nt['name']}: {', '.join(f['name'] for f in nt['flds'])}")


def find_notetype(col: Collection, note: Note) -> dict | None:
    nt = col.models.by_name(note.notetype)
    if nt is None:
        # Tolerate case/accent differences ("sona" finds "Sõna"), then allow a
        # unique suffix ("sõna" finds "Eesti sõna", "rektsioon" "Eesti rektsioon").
        want = norm(note.notetype)
        for test in (lambda n: n == want, lambda n: n.endswith(want)):
            matches = [m for m in col.models.all() if test(norm(m["name"]))]
            if len(matches) == 1:
                nt = matches[0]
                break
    if nt is None and note.stock is not None:
        print(f"Note type {note.notetype!r} not found, creating it")
        stock = _get_stock_notetype(col, note.stock)
        stock["name"] = note.notetype
        col.models.add_dict(stock)
        nt = col.models.by_name(note.notetype)
    return nt


def build_note(col: Collection, note: Note, warn=print) -> tuple[AnkiNote, list[int]]:
    """Turn a Note into an unsaved Anki note, or raise ValueError. Also returns
    the indices of the fields the input set (computed fields excluded)."""
    nt = find_notetype(col, note)
    if nt is None:
        raise ValueError(f"note type {note.notetype!r} does not exist in the collection")
    anki_note = col.new_note(nt)
    names = [f["name"] for f in nt["flds"]]
    if isinstance(note.fields, list):
        for i, value in enumerate(note.fields[: len(names)]):
            anki_note.fields[i] = value
    else:
        index = {norm(n): i for i, n in enumerate(names)}
        unknown = [k for k in note.fields if norm(k) not in index]
        if unknown:
            raise ValueError(
                f"field(s) {', '.join(unknown)} not in note type {nt['name']!r} "
                f"(its fields: {', '.join(names)})"
            )
        for key, value in note.fields.items():
            anki_note.fields[index[norm(key)]] = value
    if not anki_note.fields[0]:
        raise ValueError(f"first field {names[0]!r} is empty")
    # Identity comes from the input, before computed fields are filled.
    given = [i for i, v in enumerate(anki_note.fields) if v]
    key = "\x1f".join([note.deck, nt["name"], *anki_note.fields]).encode()
    anki_note.guid = "awp" + hashlib.sha256(key).hexdigest()[:20]
    anki_note.tags = [*note.tags, DEFAULT_TAG]

    enricher = ENRICHERS.get(norm(nt["name"]))
    if enricher:
        values = dict(zip(names, anki_note.fields))
        enricher(values, warn)
        anki_note.fields = [values[n] for n in names]
    return anki_note, given


def is_duplicate(col: Collection, anki_note: AnkiNote, given: list[int]) -> bool:
    """An existing note of the same type whose first field and every other
    field given in the file are equal (e.g. same word and same gloss). Several
    senses of one word differ in the gloss, so they are not duplicates."""
    rows = col.db.list("select flds from notes where mid = ?", anki_note.mid)
    for flds in rows:
        existing = flds.split("\x1f")
        if all(i < len(existing) and existing[i] == anki_note.fields[i] for i in given):
            return True
    return False


def add_notes(col: Collection, notes: list[Note], quiet: bool = False) -> tuple[int, int]:
    """Add notes; unless quiet, print each note with all its fields."""
    built: list[tuple[Note, AnkiNote, list[int]]] = []
    errors: list[str] = []
    warnings: list[str] = []
    for note in notes:
        try:
            anki_note, given = build_note(col, note, warn=lambda m, w=note.where: warnings.append(f"{w}: {m}"))
            built.append((note, anki_note, given))
        except ValueError as e:
            errors.append(f"{note.where}: {e}")
    if errors:  # all-or-nothing: nothing is added, nothing is uploaded
        raise SystemExit("Cannot add notes, nothing was uploaded:\n  " + "\n  ".join(errors))
    if warnings:
        print(f"{len(warnings)} warning(s)" + ("" if quiet else ":\n  " + "\n  ".join(warnings)))

    added = skipped = 0
    for note, anki_note, given in built:
        if col.db.scalar("select id from notes where guid = ?", anki_note.guid):
            reason = "added before by this tool"
        elif is_duplicate(col, anki_note, given):
            reason = "an equal note already exists"
        else:
            col.add_note(anki_note, col.decks.id(note.deck, create=True))
            added += 1
            if not quiet:
                print(f"  add  {note.label()}")
                for name, value in anki_note.items():
                    if value:
                        print(f"         {name}: {value}")
            continue
        skipped += 1
        if not quiet:
            print(f"  skip {note.label()} ({reason})")
    return added, skipped


# --------------------------------------------------------------------------- sync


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
        f"AnkiWeb requested a full sync ({ChangesRequired.Name(req)}) after notes were added. "
        "Nothing was uploaded. Sync your Anki apps, then re-run."
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path, help="CSV or JSON files with notes")
    ap.add_argument("--default-deck", default="Default", help="deck for notes that name none")
    ap.add_argument("--check", action="store_true", help="only validate the files, do not contact AnkiWeb")
    ap.add_argument("--quiet", action="store_true", help="don't print note contents (counts only)")
    ap.add_argument("--dry-run", action="store_true", help="download and add notes locally, but do not upload")
    args = ap.parse_args()

    notes = read_notes(args.files, args.default_deck)
    print(f"Read {len(notes)} note(s) from {len(args.files)} file(s)")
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
            if args.dry_run:
                print_notetypes(col)

            added, skipped = add_notes(col, notes, args.quiet)
            print(f"Added {added}, skipped {skipped} existing")
            if args.dry_run:
                print("Dry run: nothing uploaded")
            elif added:
                print("Uploading changes to AnkiWeb...")
                sync(col, auth, allow_full_download=False)
                print("Done. Sync your Anki apps to see the new cards.")
        finally:
            col.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
