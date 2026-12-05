# ankiweb-proxy

Add Anki cards to your AnkiWeb account by committing CSV files. A GitHub Actions
workflow logs in to AnkiWeb, adds the cards and syncs them up. Your Anki apps
get them on their next sync.

## Setup (once)

1. In the repo, open **Settings → Secrets and variables → Actions** and add:
   - `ANKIWEB_USER`: your AnkiWeb email
   - `ANKIWEB_PASS`: your AnkiWeb password
2. Make sure your account already has a collection on AnkiWeb: you've synced
   at least once from Anki desktop, AnkiMobile or AnkiDroid.

## Adding cards

Put a CSV file in `cards/inbox/` and push. The **Upload cards to AnkiWeb**
workflow runs, uploads the cards, and moves the file to `cards/done/<date>/`.

```csv
deck,front,back,tags,type
Estonian::Words,tere,hello,greetings,reverse
Geography,What is the capital of Estonia?,Tallinn,,basic
Geography,"The {{c1::Baltic}} Sea borders Estonia.",,,cloze
```

| column | required | meaning |
|--------|----------|---------|
| `front` | yes | front side, or cloze text for `cloze` (HTML allowed) |
| `back`  | no  | back side, or "Back Extra" for `cloze` |
| `deck`  | no  | deck name, `::` for subdecks; created if missing (default `Default`) |
| `tags`  | no  | space-separated tags; `ankiweb-proxy` is always added |
| `type`  | no  | `basic` (default), `reverse`, `typing`, `cloze` |

See `cards/example.csv`. Files outside `cards/inbox/` are never uploaded.

You can also start the workflow from the **Actions** tab (**Run workflow**),
with an optional *dry run* that downloads your collection and adds the cards
locally without uploading anything.

## Safety

- The script only ever **downloads** a full collection. It never does a full
  upload, so it can't overwrite your AnkiWeb collection. If AnkiWeb asks for
  a full sync after the cards are added, the run stops without uploading.
- Each card gets a stable ID made from deck + type + front, so a file that
  is uploaded twice doesn't create duplicates. To change a card that was
  already uploaded, edit it in Anki; changing the CSV won't update it.
- Only one run syncs at a time. Avoid editing in Anki at the exact moment
  a run is syncing.
- Media (images and audio) isn't uploaded yet.

## Local use

```sh
pip install -r requirements.txt
python scripts/ankiweb_sync.py --check cards/inbox/*.csv   # validate only
ANKIWEB_USER=... ANKIWEB_PASS=... python scripts/ankiweb_sync.py cards/inbox/*.csv
```
