# ankiweb-proxy

Add Anki notes to your AnkiWeb account from GitHub Actions. You pass the cards
with the run; a workflow logs in to AnkiWeb, adds the notes and syncs them up.
Your Anki apps get them on their next sync. Cards are not stored in the repo,
and no desktop Anki or AnkiConnect is needed.

- [Setup](#setup-once)
- [Adding cards via GitHub Actions](#adding-cards-via-github-actions)
- [Card formats](#card-formats): [CSV](#csv-simple-cards), [JSON](#json-any-note-type), [your note types](#your-note-types)
- [Safety](#safety)

## Setup (once)

1. In the repo, open **Settings → Secrets and variables → Actions → Secrets**
   and add two *repository secrets*:
   - `ANKIWEB_USER`: your AnkiWeb email
   - `ANKIWEB_PASS`: your AnkiWeb password
2. Your account must already have a collection on AnkiWeb: you've synced at
   least once from Anki desktop, AnkiMobile or AnkiDroid.

## Adding cards via GitHub Actions

The workflow is `.github/workflows/upload-cards.yml` (**Upload cards to
AnkiWeb**). It only runs when started by hand or through the API, and takes
two inputs:

| input | meaning |
|-------|---------|
| `cards`   | the cards, as [JSON or CSV](#card-formats). Text starting with `{` or `[` is read as JSON, anything else as CSV. |
| `dry_run` | `true` to check without uploading (default `false`) |

### From the GitHub website

**Actions → Upload cards to AnkiWeb → Run workflow**, paste the cards into
**cards**, optionally tick **dry run**, and click **Run workflow**.

### From the command line (this is what Claude uses)

```sh
# cards in a file
gh api -X POST repos/OWNER/ankiweb-proxy/actions/workflows/upload-cards.yml/dispatches \
  -f ref=main -F 'inputs[cards]=@batch.json' -f 'inputs[dry_run]=true'

# cards inline
gh api -X POST repos/OWNER/ankiweb-proxy/actions/workflows/upload-cards.yml/dispatches \
  -f ref=main -f 'inputs[cards]={"deck":"Eesti","notes":[{"type":"sõna","sona":"tere","vene":"привет"}]}'
```

The call returns nothing on success; find the run with
`gh api 'repos/OWNER/ankiweb-proxy/actions/runs?event=workflow_dispatch&per_page=1'`.

### Dry run

Do one before a big or unusual batch. A dry run:

- downloads your collection and adds the notes to a throwaway copy
- prints each note it would add, with all its fields (computed ones included), and each it would skip
- prints every note type in your collection with its fields, which is handy
  for writing JSON
- reports errors such as unknown note types or field names
- uploads nothing

### What a run does

1. Logs in and downloads your whole collection (a full **download**, never an
   upload).
2. Validates every note. If any note has an error, nothing is added and
   nothing is uploaded.
3. Fills computed fields (`Eesti sõna` notes, see [computed fields](#computed-fields)).
   Adds the notes, skipping ones that already exist (see [Safety](#safety)).
   Decks are created if missing. Every note gets the tag `ankiweb-proxy`.
4. Syncs the new notes up.

A real run's log shows only counts, not card text. A dry run's log shows each
note.

### Limits and privacy

- GitHub limits the inputs to about **64 KB** in total, roughly 100–200
  `sõna` notes. Split bigger batches into several runs.
- Nothing is committed, but the inputs of a run are stored with it, and in a
  **public** repo anyone can open the Actions page and its logs. Make the
  repo private if your cards include personal example sentences. Run logs are
  deleted after 90 days by default.
- Media (images, audio) isn't uploaded yet.

## Card formats

Files are UTF-8. Field values may contain HTML.

### CSV: simple cards

For quick cards using Anki's built-in note types. Header row required; only
`front` is required.

```csv
deck,front,back,tags,type
Geography,What is the capital of Estonia?,Tallinn,geography,basic
Estonian::Words,tere,hello,greetings,reverse
Geography,"The {{c1::Baltic}} Sea borders Estonia.",,,cloze
```

| column  | meaning |
|---------|---------|
| `front` | front side; for `cloze`, the text with `{{c1::...}}` |
| `back`  | back side; for `cloze`, the *Back Extra* field |
| `deck`  | deck name, `::` for subdecks (default `Default`) |
| `tags`  | space-separated tags |
| `type`  | `basic` (default) → *Basic*; `reverse` → *Basic (and reversed card)*; `typing` → *Basic (type in the answer)*; `cloze` → *Cloze* |

If your collection lacks the built-in note type (for example because it has a
localized name), it is created with that English name.

### JSON: any note type

For your own note types. Fields are given by name.

```json
{
  "deck": "Eesti",
  "notes": [
    {"type": "sõna", "sona": "kehtestama", "vene": "вводить, устанавливать", "tags": ["allikas::töö"]}
  ]
}
```

- `deck`, at the top or per note: deck name (default `Default`).
- `type`, required per note: note type name. It must already exist in your
  collection (custom note types are never created).
- `tags`, optional per note: list or space-separated string.
- Every other key is a field of that note type.

**Name matching** ignores case, accents and punctuation:
- Fields: `sona` matches `Sõna`, `markus` matches `Märkus`, `lauseVene`
  matches `LauseVene`.
- Note types: an exact match first, then a unique ending, so `sõna` finds
  **Eesti sõna** and `rektsioon` finds **Eesti rektsioon**.

A key that matches no field is an error, and the message lists the note
type's real fields. Fields you leave out stay empty. The first field must not
be empty.

**Values:** text or numbers. `true` becomes `1`; `false` and `null` become
empty.

A bare list `[{...}, {...}]` also works. A **dry run** prints every note type
in your collection with its fields.

### Your note types

From the collection on AnkiWeb (as of the last dry run):

| note type | fields |
|-----------|--------|
| Eesti sõna | Sõna, Vormid, Vene, Vihje, Lause, LauseAuk, LauseVene, Rektsioon, Märkus, Meta, Heli, Passiivne, Raske |
| Eesti rektsioon | Tekst, Rektsioon, Vene, Märkus, Meta |
| Eesti osastav | Sõna, Omastav, OsSg, OsMitm, TunnusSg, TunnusMitm, EkiRida, KõikMitm, Tüüp, Tüübisõna, Inglise, UtSg, UtMitm |
| Eesti | Nimetav (MA-inf), Omastav (DA-inf), Osastav (olevik), Vene, Näide |
| English | English, Definition, Example, Source, Russian |
| Basic (and reversed card), Basic (optional reversed card), Cloze, Image Occlusion | built-in |

### `Eesti sõna` notes (Estonian vocabulary)

One sense of one Estonian word, prompted from Russian. These are the notes
the `estonian-anki` skill writes (`"type": "sõna"`). You write the fields
marked *input*; the workflow computes the rest.

| field | key | filled by | meaning | example |
|-------|-----|-----------|---------|---------|
| Sõna      | `sona`      | input | Estonian lemma: dictionary form, `ma`-infinitive for verbs (first field) | `kuuluma` |
| Vormid    | `vormid`    | **computed** | principal parts, see below | `kuuluma, kuuluda, kuulun` |
| Vene      | `vene`      | input | Russian gloss, one sense | `принадлежать` |
| Vihje     | `vihje`     | input | 2–3 word cue that makes the Russian prompt unambiguous: sense, domain, typical object | `кому-л., вещь` |
| Lause     | `lause`     | input + **computed** | example sentence, ≤12 words, target word inflected; the target gets `<b>…</b>` | `See auto <b>kuulub</b> minu vennale.` |
| LauseAuk  | `lauseAuk`  | **computed** | `Lause` with the bold word replaced by `____` | `See auto ____ minu vennale.` |
| LauseVene | `lauseVene` | input | Russian translation of the sentence | `Эта машина принадлежит моему брату.` |
| Rektsioon | `rektsioon` | input (optional) | case government, if it matters for the word | |
| Märkus    | `markus`    | input (optional) | free note | |
| Meta      | `meta`      | **computed** (partly) | `part of speech · tase CEFR · sagedus N` | `tegusõna · tase A2 · sagedus 21875` |
| Heli      | `heli`      | not set | audio | |
| Passiivne | `passiivne` | input (optional) | `true` for recognise-only words (bureaucratic, legal, literary) | |
| Raske     | `raske`     | not set | difficulty flag | |

#### Computed fields

`scripts/enrich.py` fills these with the Vabamorf morphological analyser
(`estnltk`), only when they're empty. A value given in the input always wins.

- **Vormid**, principal parts:
  - verbs: `ma`-infinitive, `da`-infinitive, present 1st person singular:
    `kuuluma, kuuluda, kuulun`, `nägema, näha, näen`
  - nouns, adjectives, etc.: nominative, genitive, partitive singular:
    `inimene, inimese, inimest`, `uus, uue, uut`
  - words that don't inflect: just the word (`kiiresti`)
  - forms with variants are joined with `/`
- **Lause**: if no word is bold yet, the first word whose lemma is `Sõna`
  is wrapped in `<b>…</b>` (`Ma ei näinud teda.` → `Ma ei <b>näinud</b> teda.`).
  If the analyser can't find it (irregular or ambiguous forms), mark the word
  yourself with `<b>…</b>`.
- **LauseAuk**: `Lause` with each `<b>…</b>` replaced by `____`.
- **Meta**: only the part of speech (`tegusõna`, `nimisõna`, `omadussõna`,
  `määrsõna`, `kaassõna`, `sidesõna`, `asesõna`, `arvsõna`, …). The CEFR
  level (`tase`) and corpus frequency (`sagedus`) come from the
  `estonian-anki` skill's lexicon files, which this repo doesn't have. Give
  the full `meta` in the input if you have it.

Not computed: `Rektsioon` (give it in the input when it matters), `Heli`,
`Raske`, and the red highlighting of surprising forms in `Vormid` that the
skill's `build.py` adds. Multi-word entries such as `aru saama` get no
computed fields (a warning says so); write them in full.

The dry run prints every field of every note it would add, so check
computed values there before uploading.

```json
{"deck": "Eesti", "notes": [
  {"type": "sõna", "sona": "kuuluma",
   "vene": "принадлежать", "vihje": "кому-л., вещь",
   "lause": "See auto kuulub minu vennale.",
   "lauseVene": "Эта машина принадлежит моему брату."}
]}
```

### `Eesti rektsioon` notes

A cloze card for a word whose case government has to be learned. Hide the
case *ending*, not the word, with exactly one `c1`.

| key | meaning |
|-----|---------|
| `tekst`     | sentence with the ending clozed (first field): `Ta suhtub oma töö{{c1::sse}} väga tõsiselt.` |
| `vene`      | Russian meaning, with the government: `относиться к чему-л.` |
| `markus`    | free note (optional) |
| `rektsioon`, `meta` | optional; not computed by this tool |

This note type has no `Sõna` field, so don't include a `sona` key; it would
be rejected.

```json
{"deck": "Eesti", "notes": [
  {"type": "rektsioon",
   "tekst": "Ta suhtub oma töö{{c1::sse}} väga tõsiselt.",
   "vene": "относиться к чему-л.", "markus": ""}
]}
```

## Safety

- **Never overwrites AnkiWeb.** The script only ever downloads a full
  collection. If AnkiWeb asks for a full sync after notes are added, the run
  stops without uploading.
- **No duplicates.** A note is skipped if a note of the same type already
  has the same first field and the same value in every field the file sets.
  This also catches notes added from desktop Anki. Two senses of one word
  differ in `vene`, so both are added.
- **Edits don't propagate.** Sending a changed version of a note that was
  already uploaded adds a new note (the old one stays); fix notes in Anki.
- **One run at a time.** Runs are queued. Avoid editing in Anki at the exact
  moment a run is syncing.
- **Secrets** are only passed to workflow runs, never to pull requests from
  forks.

## Local use

```sh
pip install -r requirements.txt
python scripts/ankiweb_sync.py --check batch.json       # validate a file only
ANKIWEB_USER=... ANKIWEB_PASS=... python scripts/ankiweb_sync.py --dry-run batch.json
```
