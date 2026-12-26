# ID3 Manager

CLI that identifies audio with ACRCloud, fetches metadata from Discogs, writes tags, and renames files and album folders.

**Read [flows.md](flows.md) before changing processing order, prompts, cue handling, or sync.** Update it in the same change when a flow changes.

## Commands

Run from this folder with `.venv` active:

```sh
python -m pytest -q
python main.py /path/to/album --dry-run
```

## Layout

- `main.py`: CLI entry point, builds the clients; `config.py`: credentials from `.env`
- `processor/`: orchestration (`dispatch`, `matching`, `finalize`, `cue`, `split`, `sync`)
- `id3_handler/`: tag reading and writing, one handler per format in `tag_handlers/`
- `folder_manager/`: disc detection, naming, renames
- `cue_sheet.py`, `cue_splitter.py`: parse and edit `.cue` files, split FLAC images
- `acrcloud_client.py`, `discogs_client/`: lookups
- `interactive/`: prompts and display
- `onedrive_sync/`: rclone wrapper
- `models.py`: shared dataclasses and enums
- `plans/`: design docs, pending and past; not a reference for current behavior

## Coding standards

- Prefer `match`/`case` over `if`/`elif` chains when branching on a value or type.
- No magic strings or numbers: always use a named constant, an `Enum`/`StrEnum`, or a `Literal` type. Shared enums go in `models.py`.
- Prefer dependency injection: pass collaborators in through the constructor or as parameters, typed as a `Protocol` where implementations vary (e.g. `RemoteSync`), instead of creating them inside.
- Always add appropriate test coverage in `tests/` for new or changed behavior, including failure paths. Mock network and rclone calls.

## Plans

Write every plan to `plans/YYYYMMDD-short-kebab-title.md` (e.g. `plans/20261225-flac-cue-virtual-tracks.md`) so it can be reviewed offline. Keep that file up to date when the plan changes.

## Conventions and traps

- Imports are flat (`from models import ...`). Run `main.py` directly; `python -m id3_manager` fails.
- `ID3Processor` and `FolderManager` are facades. Put logic in their submodules.
- Write tags through `ID3Handler.write_tags()`, which restores the original file if a write fails.
- Tracks of an unsplit FLAC + `.cue` image are virtual (`af.cue_track` is set) and share one file. Never write or rename them individually; use `processor/cue.py`.
- Local changes queue folders for OneDrive, flushed later with `rclone sync`, which **deletes remote files missing locally**. A folder rename queues the parent folder, and `--yes` skips the sync prompt.
- Use `--dry-run` before running on real music.
