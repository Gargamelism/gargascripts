# Add CLAUDE.md to id3_manager

Status: implemented 2026-12-26.

Add `python/id3_manager/CLAUDE.md`, correct `flows.md`, and fix the `--help` examples. No behavior changes.

## CLAUDE.md

- **Location:** `id3_manager/`, beside `flows.md`, not the `gargascripts` root.
- **Flows:** read `flows.md` before changing processing order, prompts, cue handling or sync; update it in the same change.
- **Commands**, run from `id3_manager/` with `.venv` active: `python -m pytest -q` and `python main.py <path> --dry-run`.
- **Layout:** one line per module or package; `plans/` is history, not current behavior.
- **Coding standards:** prefer `match`/`case`; always constants, enums or `Literal`; prefer dependency injection; always add appropriate test coverage.
- **Conventions and traps:**
  - Imports are flat, so run `main.py` directly and not as a package
  - `ID3Processor` and `FolderManager` are facades; logic goes in their submodules
  - Tag writes go through `ID3Handler.write_tags()`, which restores the original file on failure
  - Unsplit FLAC + `.cue` tracks are virtual (`af.cue_track`) and share one file
  - OneDrive changes are queued, then flushed with `rclone sync`, which deletes remote files missing locally
  - A folder rename queues the parent folder, and `--yes` skips the sync prompt

## flows.md

- Replace the removed `moveto()`, `copyto()`, `commit_with_rollback()` and `_recover_diverged_rename()` steps with the queue, then `_maybe_flush_pending_sync()`, after each folder and at the end.
- Add the `--sync-only` path and the final `_review_skipped_files()` step.
- Show Quit as an immediate exit that leaves queued syncs unflushed.

## main.py

- Change the six `--help` examples from `python -m id3_manager`, which fails on the flat imports, to `python main.py`.

## Checks

- Tests: 772 passed, 2 skipped.
- `--help` prints the corrected examples.
- Not done: rendering the `flows.md` diagram (no Mermaid tool installed).
