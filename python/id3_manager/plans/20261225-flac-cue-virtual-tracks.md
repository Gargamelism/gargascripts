# Single-FLAC + CUE albums: virtual tracks (tag flow) + separate splitter

> Paths are relative to `gargascripts/python/id3_manager/`. Verified 2026-12-25 (line numbers checked against the working tree, including the uncommitted `processor/dispatch.py` change).
> Baseline: `.venv/bin/python -m pytest -q` gives 697 passed, 2 skipped (with the uncommitted `processor/dispatch.py` change).

## Context
A common rip layout is `Album.flac` plus `Album.cue`: one audio file, with the track boundaries in the CUE
(`INDEX 01 mm:ss:ff`, 75 frames/s). Today the folder is treated as one track. ACR samples 50/0/25/75% of the
whole disc, Discogs matches a single title, and the rename turns the image into `... - 01 - <title>.flac`.
(`grep -ri cue` over `*.py` and `flows.md` finds nothing today, so this is all new code.)

Goal: detect this layout and expand the FLAC into **virtual tracks**, one `AudioFile` per CUE track, each with a
`(start, end)` window. They then go through the **unchanged** flow (ACR → Discogs → collisions → confirm/edit →
apply → renames → folder rename). Only the edges change: discovery, ACR segment positions, display names, and the write and rename steps.

Two outputs, built as two separate pieces. There is no CLI flag: the choice is made per folder, at the start of its flow.

```
_process_folder(folder) ──► cue image(s) found? ──no──► normal flow
                                 │yes
                                 ▼
                 "Split <image> into N tracks? [y/N]"
                   │y                              │n (default; also -y/auto_yes and --dry-run)
                   ▼                               ▼
      split → move originals to .cue_image/     A. virtual tracks (§2–§6)
      → re-read folder (originals ignored)
      → normal multi-file flow
```
- **A. Tag flow (when the split is declined):** keep the single FLAC. On Apply, rewrite the `.cue` (per-track TITLE/PERFORMER) and write
  album-level tags into the FLAC.
- **B. Splitter (separate code, offered per folder):** at the start of each folder's flow, if a single-FLAC+CUE image is identified, offer to split it.
  If accepted, cut the image into per-track FLACs, move the originals out of the way, re-read the folder, and let the normal multi-file flow handle the new files;
  the original image is ignored from then on. Nothing in `processor/` imports it except two hook lines (folder path and single-file path).

Both share a single, low-level CUE parser (`cue_sheet.py`). No new dependencies: the parser is hand-written,
and the splitter uses `soundfile` (`requirements.txt`: `soundfile>=0.14.0`) plus `mutagen>=1.47.0`, both already required.
`numpy` is not listed but comes in with soundfile/librosa, and the tests already import it directly.

### Existing behaviour this plan relies on (verified)
- **Write merge: existing tags win.** `SafeWriter.write` (`id3_handler/backup.py:31-33`) with `preserve_existing=True`
  runs `metadata = existing.merge_with(metadata)`. `TrackMetadata.merge_with` (`models.py:140-153`) returns `self.X or other.X`,
  where `self` is the existing tags. So a write only fills empty fields. `apply_tag_changes` always passes `preserve_existing=True`.
- **`None` is never a delete.** Every tag handler writes a field only when it is truthy (e.g. `id3_handler/tag_handlers/flac.py:46-69`).
  No handler has `del`/`pop`/`clear`. So a `TrackMetadata` with `title=None, track_number=None` leaves those tags alone.
- **`SafeWriter`** keeps the whole file in memory (`path.read_bytes()`), restores it on a failed write or a failed re-read,
  and raises `RuntimeError`. There is no on-disk backup file.
- **No dict is keyed by `file_path`.** The only collision risk is `AudioFile` identity (§2).
- **No code compares the file count with the tracklist length.** `total_tracks` always comes from `len(release.tracklist)` (`processor/matching.py:66`, `:289`).

## Execution order
1. **Sequential, first:** `cue_sheet.py` + `tests/test_cue_sheet.py` (§1). It has no dependencies. Freeze the dataclass shapes before step 2 starts.
2. **In parallel:** Track A (§2–§7) and Track B (§8).
   - Files touched by A only: `models.py`, `processor/cue.py` (new), `processor/finalize.py`, `processor/dispatch.py`,
     `processor/matching.py`, `acrcloud_client.py`, `interactive/display.py`, `interactive/editing.py`, `interactive/search.py`, `tests/test_cue_flow.py` (new).
   - Files touched by B only: `cue_splitter.py` (new), `tests/test_cue_splitter.py` (new). No `main.py`/`config.py` change (no flag).
   - **Shared files** (small, non-overlapping hunks; merge B after A):
     - `processor/__init__.py`: B adds the hook in `_process_folder` (:146) and the dot-folder filter in `_process_recursive` (:120-134). A touches nothing there.
     - `processor/dispatch.py`: B adds the single-file hook in `process_single_file` (:95), right after `af` is built and before A's cue expansion there (§3).
     - `interactive/__init__.py`: A edits `:143`. B appends a new method `confirm_cue_split`.
   - **Inside Track A, after §2 lands** (it adds the fields that the rest read): §3, §4, §5+§6 and the `display_name`
     replacements can go in parallel. §5 and §6 share `processor/cue.py` and `processor/finalize.py`, so give them to one developer.
     §7 tests can be written alongside each part.
3. **Sequential, last:** full test run (`.venv/bin/python -m pytest -q`; expect 697 + new tests passing, 2 skipped).
   Then a dry run against a real flac+cue folder: `--dry-run`, then `--skip-acr`, then the full run, answering **n** to the split offer (virtual tracks).
   Then run again on a copy of the folder and answer **y** (split, re-read, multi-file flow).

## 1. CUE parser/writer: new `cue_sheet.py` (~120 lines, top level next to `utils.py`)
- Dataclasses (plain `@dataclass`, no imports from the rest of the package except `TrackMetadata` for `write_cue`):
  ```
  CueTrack(number: int, title: Optional[str], performer: Optional[str],
           start_frames: int,            # INDEX 01 in CD frames: (mm*60+ss)*75+ff, exact integer
           start_sec: float,             # start_frames / 75
           end_frames: Optional[int], end_sec: Optional[float])   # next track's start; None = end of file
  CueSheet(path: str, file_name: Optional[str], title, performer, date, genre: Optional[str],
           tracks: list[CueTrack], is_single_image: bool,
           encoding: str,                # "utf-8-sig" only if a BOM was present, "utf-8", or "cp1252"
           newline: str,                 # "\r\n" if the first line ending is CRLF, else "\n"
           lines: list[str])             # original lines without line endings
  ```
  The splitter uses the integer `start_frames`/`end_frames` (§8), so it never rounds floats.
- `parse_cue(path) -> CueSheet`. Read the bytes. If they start with `\xef\xbb\xbf`, decode as `utf-8-sig`; otherwise try `utf-8`,
  then fall back to `cp1252`. Remember which one worked. Match each line after `strip()`, with keywords case-insensitive:
  - `REM DATE <v>`, `REM GENRE <v>` (value may be quoted), top-level `TITLE "<v>"` / `PERFORMER "<v>"` (before the first `TRACK`).
  - `FILE "<name>" <type>`, or an unquoted name: everything before the last token.
  - `TRACK nn AUDIO` (non-`AUDIO` tracks are skipped), then per-track `TITLE`/`PERFORMER`.
  - `INDEX 01 mm:ss:ff` (`mm` may exceed 99; `ff` < 75). `INDEX 00` (pregap) is ignored and stays in `lines`.
  - `end` of track *n* = `start` of *n+1*. The last track's end is `None`, meaning end of file.
  - More than one `FILE` line (already split) sets `is_single_image = False`.
  - A malformed cue (no `INDEX 01` on some track, or an unreadable file) raises `ValueError`. The caller (§3, §8) catches it, logs a warning, and skips the cue.
- `write_cue(sheet, updates: dict[int, TrackMetadata], album: Optional[TrackMetadata], file_name: Optional[str] = None) -> bytes`.
  Rewrite a copy of `sheet.lines` in place:
  - For track numbers in `updates`: replace the track's `TITLE`/`PERFORMER` line, or insert it right after its `TRACK nn AUDIO` line,
    indented like the next line (default 4 spaces). A `None` value leaves the line alone (same rule as the tag handlers).
  - If `album` is given: top-level `TITLE` = `album.album`, `PERFORMER` = `album.album_artist`, `REM DATE` = `album.year`,
    `REM GENRE` = `album.genre`. Replace each, or insert it before the first `FILE` line.
  - `file_name`: replace the name inside the `FILE` line and keep its type token (`WAVE`).
  - Every other line stays byte-identical: `FLAGS`, `ISRC`, `INDEX 00`, `REM COMMENT`, `CATALOG`.
  - CUE has no escaping, so `"` in a value becomes `'`.
  - Join with `sheet.newline` and keep a trailing newline if the original had one. Encode with `sheet.encoding`.
    If `cp1252` cannot encode a new value, re-encode the whole file as `utf-8-sig` and log one warning.
- `resolve_image_path(sheet, flac_paths: list[str]) -> Optional[str]`, the single detection rule shared by §3 and §8. Order:
  1. exact `FILE` name, case-insensitive, among `flac_paths`;
  2. same stem as the `FILE` name with `.flac` (cues often still say `CDImage.wav`/`.ape`);
  3. same stem as the `.cue` file with `.flac`;
  4. the only entry in `flac_paths`, if there is exactly one.
  Returns `None` when nothing matches (the caller skips the cue).
- Tests `tests/test_cue_sheet.py`: each `resolve_image_path` step, plus `None` with two unrelated FLACs; frame math (`01:02:37` → 4687 frames, 62.4933 s); pregap `INDEX 00` ignored for start but kept;
  cp1252 file with `é`; BOM file round-trips with BOM; CRLF kept; multi-FILE gives `is_single_image=False`; unquoted FILE name;
  write round-trip with empty `updates` and `album=None` is byte-identical; an inserted TITLE goes after `TRACK`; `"` → `'`; non-cp1252 title switches to utf-8-sig.

## 2. Model: `models.py`
- `AudioFile` (`models.py:213-258`, `@dataclass`, not frozen) gets two fields with defaults, after `discogs_track`:
  `cue_track: Optional["CueTrack"] = None` and `cue_sheet: Optional["CueSheet"] = None`
  (the sheet is shared by reference by all virtual tracks of one image). Import from `cue_sheet` under `TYPE_CHECKING` only, so the model keeps no runtime dependency.
- **`__hash__` (:225) / `__eq__` (:228-231) become keyed on `(file_path, cue_track.number if cue_track else None)`.** This is required, because these all dedupe on identity today:
  - `processor/__init__.py:213-215`, :218: `files_needing_work` set in `_process_folder_lookups` (only one virtual track would be processed).
  - `processor/__init__.py:241-243`, :246: the same in `_process_disc`.
  - `processor/dispatch.py:47`, :61-64, :67: the `conflicting` set (`proposed_tags = None` and `skipped_files.extend` would reach only one sibling; one conflicting track would drop all siblings from review).
  - `processor/dispatch.py:89`: `af not in changed` / `af not in conflicting`.
  - `interactive/editing.py:44`: the collision edit menu would collapse two colliding tracks of one FLAC into one entry.
  - The existing tests that pin identity (`tests/test_models.py:265`, `:279`, `:281`) keep passing, because `cue_track` is `None` for them.
- `needs_rename` (`models.py:243-246`) returns `False` when `cue_track` is set (the image is renamed as a pair; see §6).
- New property `display_name -> str`: `Path(self.file_path).name`, or for a virtual track
  `f"{name} [{n:02d} @ {mm:02d}:{ss:02d}]"` from `cue_track.number` / `start_sec`.
- Replace `Path(af.file_path).name` with `af.display_name` at these 18 sites (all on an `AudioFile`):
  - `processor/dispatch.py:42`, `:138`, `:209`
  - `processor/finalize.py:22`, `:35` (**not** `:191`, the sort key in `discover_audio_files`, which needs to stay the real filename; virtual tracks sort by `track_number` first anyway)
  - `processor/matching.py:75`, `:82`, `:113`, `:180`, `:296`, `:309`
  - `interactive/__init__.py:143`
  - `interactive/display.py:18`
  - `interactive/editing.py:19`, `:50`, `:143`, `:184`
  - Indirect: `processor/dispatch.py:149` passes `af.file_path` to `prompts.handle_no_acr_match`, and `interactive/search.py:44-45` uses it only for display.
    Pass `af.display_name` at the call site and leave `search.py` alone (`Path(name).name` on a display name is a no-op).
- Leave alone, because they name real files: `processor/finalize.py:96`, `:103`, `:108`, `:112` (`handle_file_renames`),
  `interactive/__init__.py:215` (`confirm_file_renames`), `folder_manager/disc.py:184`, `interactive/display.py:171`.

## 3. Discovery: `processor/finalize.py:discover_audio_files`
`discover_audio_files(proc, folder_path) -> List[AudioFile]` (`finalize.py:169`) builds `AudioFile(file_path, format, current_tags=proc.id3_handler.read_tags(path))` (:176-181)
and sorts by `(disc_number or 0, track_number or 999, filename)` (:187-193). Insert
`audio_files = _cue.expand_cue_images(proc, folder_path, audio_files)` **between the build and the sort** (new module `processor/cue.py`, imported as `from processor import cue as _cue`, the same way as the other processor sub-modules).
Callers need no change: `_process_folder` (`processor/__init__.py:147`) and `_process_folder_lookups` per disc folder (:198), both through the shim at `processor/__init__.py:323`.

`expand_cue_images(proc, folder_path, audio_files) -> List[AudioFile]`:
- For each `*.cue` in `folder_path` (`Path.iterdir()`, suffix `.cue` case-insensitive): `parse_cue`. On `ValueError` log a warning and skip.
  Skip it if it is not `is_single_image` or has fewer than 2 tracks.
- Resolve the image with `cue_sheet.resolve_image_path(sheet, [af.file_path for unclaimed .flac AudioFiles])` (defined in §1, shared with §8),
  then pick the `AudioFile` with that path. A FLAC already claimed by an earlier cue is left out of the list, so it is not matched again.
- Replace that `AudioFile` with one per track (`format=AudioFormat.FLAC`, `cue_sheet=sheet`, `cue_track=t`). `flac = image.current_tags`:
  ```
  TrackMetadata(
    title=t.title,
    artist=t.performer or sheet.performer or flac.artist,
    album=flac.album or sheet.title,
    album_artist=flac.album_artist or sheet.performer,
    track_number=t.number, total_tracks=len(sheet.tracks),
    disc_number=flac.disc_number, total_discs=flac.total_discs,
    year=flac.year or int(sheet.date[:4]) if it parses, genre=flac.genre or sheet.genre)
  ```
  The CUE wins for title/artist/track/total; the FLAC wins for album-level fields.
- `process_single_file` (`processor/dispatch.py:95`, reached from `process()` at `processor/__init__.py:70` when the path is a file):
  after building `af`, B's split offer runs first (§8). If the split was declined (or not offered) and `af` is a `.flac`,
  call `_cue.expand_cue_images(proc, str(Path(file_path).parent), [af])`. If that returns more than one file:
  - `rename_only`: print `Skipping cue image under --rename-only: <name>` and return (pair rename under `--rename-only` is out of scope).
  - `edit_only`: `proc.stats.skipped_files.extend(tracks)` and return (same as the existing single-file `edit_only` branch).
  - otherwise call `process_files(proc, tracks)` (`dispatch.py:32`) instead of the single-file path.
- Recursive scan (`_process_recursive` rglobs supported extensions, so a cue folder is found through its `.flac`), multi-disc `CD1/CD2` folders and `_process_disc` already go through `discover_audio_files`, so they work unchanged.
- `proc.stats.total_files` is incremented per `AudioFile` (`dispatch.py:131`), so the summary counts tracks, which is what we want.

## 4. ACR within the window: `acrcloud_client.py`, `processor/dispatch.py`
- Current code: `recognize(self, audio_path, duration_seconds=15, attempt=0)` (`acrcloud_client.py:47`) computes
  `duration_sec = self._audio_handler.get_audio_duration(audio_path)` and `positions_sec = [d/2, 0, d/4, 3d/4]` (:69-80), then
  `extract_audio_segment(audio_path, positions_sec[attempt], duration_seconds)`. `recognize_with_retry(self, audio_path, max_attempts=4)` (:203) calls `self.recognize(audio_path, attempt=attempt)` (:222).
- New: add `window: Optional[tuple[float, Optional[float]]] = None` as the last keyword on both. `recognize_with_retry` passes `window=window` through at :222. The 3003 rate-limit retry path is untouched.
  ```
  if window is None:                                          # today's code path, byte-for-byte: no clamp, full duration_seconds
      positions = [d/2, 0, d/4, 3d/4]; seg_len = duration_seconds
  else:
      start, end = window[0], window[1] if window[1] is not None else get_audio_duration(audio_path)
      length = end - start
      latest = max(start, end - duration_seconds)             # clamp so pos + duration_seconds <= end
      positions = [min(start + length*f, latest) for f in (0.5, 0, 0.25, 0.75)]
      seg_len = min(duration_seconds, length)                 # track shorter than 15 s
  extract_audio_segment(audio_path, positions[attempt], seg_len)   # keep positional args
  ```
  The clamp applies **only** with a window: `tests/test_acrcloud_extra.py:85` (`test_uses_segment_position_for_attempt`) asserts today's unclamped starts via
  `extract_audio_segment.call_args[0][1]`, so arguments must stay positional. The retry tests (:136-200) patch `recognize` with `return_value`/`side_effect` lists and read `c.kwargs["attempt"]`, so an extra `window=` kwarg does not break them.
- `dispatch.process_single_file_obj` (`processor/dispatch.py:139`): keep `recognize_with_retry(af.file_path)` exactly as is for normal files, and only for virtual tracks call
  `recognize_with_retry(af.file_path, window=(af.cue_track.start_sec, af.cue_track.end_sec))`. No test asserts the call args today (grep `recognize_with_retry.assert` finds nothing), but this keeps the normal path unchanged.
- The "existing tags" path (no ACR match, or `--skip-acr`; the uncommitted change at `dispatch.py:143-168`) already works, because `current_tags` carry the cue titles and the album/artist.
- Discogs: no change. `folder_release` caching (carried through `process_files`) means the first matched track fixes the release for the rest.

## 5. Apply: `processor/finalize.py:apply_tag_changes` → `processor/cue.py`
- `apply_tag_changes(proc, audio_files)` (`finalize.py:15`) today loops over files with `proposed_tags`, writes with `write_tags(..., preserve_existing=True)`,
  breaks on `RuntimeError` (`write_failed = True`), counts `proc.stats.tags_updated`, then calls `proc._handle_file_renames(audio_files)` unless `write_failed` or `no_file_rename`,
  then `proc._push_tag_writes_to_onedrive(tagged_now)` unless dry run.
- Change: at the top, split into `cue_files = [af for af in audio_files if af.cue_track]` and the rest. The existing loop runs on the rest only.
  Then `cue_ok, cue_tagged = _cue.apply_cue_changes(proc, cue_files)`; `write_failed |= not cue_ok`; `tagged_now += cue_tagged`. The rename gate and the OneDrive push below stay as they are.
- `apply_cue_changes(proc, cue_files) -> tuple[bool, list[AudioFile]]`, grouped by `cue_sheet.path`, only files with `proposed_tags`:
  - **Values** mirror the write semantics of normal files (existing wins): `merged = af.current_tags.merge_with(af.proposed_tags)` per track,
    so a cue title only changes when it was empty. `updates = {af.cue_track.number: merged}`.
    **Decision:** keep existing-wins, so cue and FLAC behave like every other file the tool writes. Making Discogs overwrite cue titles would mean passing `af.proposed_tags` instead: a one-line change, left out of v1.
  - **Album metadata** from the first track's `proposed_tags`: `TrackMetadata(album, album_artist, artist=album_artist, year, genre, disc_number, total_discs, total_tracks)`, with **no title/track_number**.
  - Dry run (`proc.args.dry_run`): `proc.prompts.print(f"  [DRY RUN] Would update cue: {cue_name} ({n} tracks)")` and one line with the FLAC album tags. Write nothing; return `(True, [])`.
  - Otherwise:
    1. `orig = Path(sheet.path).read_bytes()`; write `write_cue(sheet, updates, album_meta)` to `<cue>.tmp` and `os.replace` it onto the cue.
    2. `proc.id3_handler.write_tags(flac_path, album_meta, preserve_existing=True)` (SafeWriter backup applies).
    3. If it raises `RuntimeError` or returns `False`: restore `orig` to the cue, append to `proc.stats.errors` (same message format as `finalize.py`), and return `(False, tagged)` straight away. This mirrors the existing `break`.
    4. Success: re-parse the cue (`parse_cue`) and assign the new sheet to every sibling so §6 sees the new lines. `proc.stats.tags_updated += n` (once per track). Add one `af` per group to `tagged` (`push_tag_writes_to_onedrive` queues `Path(af.file_path).parent`, so one entry syncs both the cue and the FLAC).
- A group is all or nothing. A virtual track the user skipped (no `proposed_tags`) keeps its current cue values, because `write_cue` only touches the tracks in `updates`.

## 6. Renames
- `handle_file_renames(proc, audio_files)` (`finalize.py:73`): first line `audio_files = [af for af in audio_files if not af.cue_track]`.
  `needs_rename` already covers the rename-only path, but `apply_tag_changes` passes every file, and `should_rename_file` (`folder_manager/naming.py:81`) would otherwise rename the image to a track name.
- **Name generator.** Renames actually use `folder_manager/naming.py:generate_filename` with `sanitize_name` (:13), not `utils.generate_expected_filename`.
  Add `image_filename(metadata, ext) -> Optional[str]` in `processor/cue.py`, built from `sanitize_name` with the same CD rule as `generate_filename` (:30-48):
  `f"{artist} - {album}{' CD'+str(disc) if disc and total_discs > 1 else ''}{ext}"`, with `artist = album_artist or artist`. It returns `None` unless artist and album are set.
- **Pair rename** at the end of `apply_cue_changes` per group, skipped when `write_failed`, `proc.args.no_file_rename`, or the name is already right:
  1. `proc.prompts.confirm_file_renames([(flac_path, new_flac), (cue_path, new_cue)])` (`interactive/__init__.py:208`; `True` under `auto_yes`).
  2. Dry run: print `[DRY RUN] Would rename: ...` for both and stop.
  3. `proc.folder_manager.rename_audio_file(flac_path, new_flac)` (`folder_manager/__init__.py:137`, returns `CommitResult`; "Target file already exists" means failure).
     On failure append to `stats.errors` and stop. Then the same for the cue. If the cue rename fails, still go on to step 4 so the old cue points at the new FLAC.
  4. Rewrite the cue's `FILE` line: `write_cue(sheet, {}, None, file_name=new_flac)` (atomic write as in §5).
  5. Update `af.file_path` on **every** sibling (not just one, unlike `finalize.py:106`), plus `sheet.path` and `sheet.file_name`.
- Folder rename: `handle_folder_rename` (`finalize.py:120`) uses `get_album_info_from_files` (`folder_manager/naming.py:65`; first truthy `year`/`album` from `proposed_tags or current_tags`), so it works unchanged.
  **One guard is needed:** if `detect_multi_disc_from_metadata` (`folder_manager/disc.py:72`; max of disc_number/total_discs) returns > 1 and any file has `cue_track`, skip
  `reorganize_multi_disc_album` (`finalize.py:144`) with `proc.prompts.print("  Skipping multi-disc reorganize: folder holds a cue image")`.
  Otherwise `move_file_to_disc_folder` would run once per virtual track on the same FLAC and leave the `.cue` behind.
- Out of scope for v1: pair rename under `--rename-only`.

## 7. Track A tests: new `tests/test_cue_flow.py` (existing tests untouched)
- Fixtures: `tests/conftest.py` has no proc/args/prompts fixtures. Copy the `args` (`tests/test_main_extra.py:37`, a `Namespace` with `skip_acr=True, skip_discogs=True`),
  `config` (:63), `prompts` (:73, a `Mock` with `confirm_*` stubbed) fixtures and the `_proc` helper (:97) into the new file. Do not move them to conftest, so existing tests stay untouched.
- Real FLAC for discovery: `soundfile.write(tmp/"Album.flac", np.zeros((44100*3, 2), dtype="int16"), 44100, format="FLAC")`, then set album tags with `mutagen.flac.FLAC`.
  (The header-only `make_flac` in `tests/test_id3_handler_extra.py:69` also works for tag-only tests.)
- Cases:
  - Discovery expands one FLAC + 3-track cue into 3 `AudioFile`s with the right windows (last `end_sec is None`), cue titles, FLAC album; a multi-FILE cue is left alone; a `CDImage.wav` FILE name resolves by stem; a malformed cue is skipped with a warning.
  - Virtual tracks are distinct in a set; `needs_rename` is False; `display_name` format.
  - ACR window positions, with a `Mock` audio handler as in `tests/test_acrcloud_extra.py:18` (assert the `start_sec` passed to `extract_audio_segment`): mid-track position offset by `start`; clamping for a short last track; `end=None` uses `get_audio_duration`; no window = old positions.
  - `apply_tag_changes` with 3 virtual tracks: the cue is written once, `write_tags` is called once for the FLAC, its metadata has `title`/`track_number` `None`; `tags_updated == 3`; dry run writes nothing (cue bytes and FLAC mtime unchanged); a failing `write_tags` restores the cue bytes.
  - `handle_file_renames` never renames the image to a track name; pair rename renames both files, rewrites `FILE`, and updates every sibling's `file_path`.
  - `handle_folder_rename` skips the multi-disc reorganize for a cue folder.

## 8. Track B: splitter, new `cue_splitter.py` (separate code, top level)
- `split_image(sheet: CueSheet, flac_path: str, out_dir: str) -> list[str]` (no dry-run parameter: under `--dry-run` the offer is never made, see below):
  - `with soundfile.SoundFile(flac_path) as src:` with `sr = src.samplerate`. For each track:
    `start = t.start_frames * sr // 75`, `end = t.end_frames * sr // 75 if t.end_frames is not None else src.frames`
    (integer math; exact at 44.1/48/88.2/96 kHz because each is divisible by 75).
    `src.seek(start); data = src.read(end - start, dtype="int32", always_2d=True)`.
    Write with `soundfile.write(out, data, sr, format="FLAC", subtype=src.subtype)`, which keeps the bit depth (libsndfile scales int32 to PCM_16/PCM_24 losslessly).
  - Tags with mutagen: `s = FLAC(flac_path)`, `d = FLAC(out)`. Copy every Vorbis comment except `CUESHEET`, `TITLE`, `ARTIST`, `TRACKNUMBER`, `TOTALTRACKS`
    (`for k, v in s.tags.items(): d[k] = v`), and every picture (`for p in s.pictures: d.add_picture(p)`; no code in the package handles pictures today).
    Then set `title`, `artist` (track performer, else sheet performer, else the FLAC's artist), `tracknumber`, `totaltracks = len(sheet.tracks)`; `d.save()`.
  - Output name: `folder_manager.naming.generate_filename(metadata, ".flac")` (the generator renames use) when the tags are complete,
    otherwise `f"{n:02d} - {sanitize_name(title or 'Track')}.flac"`. If a target already exists, abort this image before writing anything.
  - Failure: track every written path. On any exception, unlink them all, re-raise as `RuntimeError`, and leave the originals in place.
- `find_images(folder_path) -> list[tuple[CueSheet, str]]`: the same rule as §3: `parse_cue` on each `*.cue` (skip on `ValueError`), `is_single_image`, ≥ 2 tracks,
  then `cue_sheet.resolve_image_path` over the folder's `*.flac` (case-insensitive suffix). Returns `(sheet, flac_path)` pairs. B never imports `processor/`.
- `offer_split(proc, folder_path, only: Optional[str] = None) -> list[str]`: the per-folder offer. Returns the paths of the new track files (empty if nothing was split).
  - Scan `folder_path` and, if `proc.folder_manager.detect_multi_disc_structure(folder_path)` finds disc subfolders, each of those too
    (`_process_folder_lookups` re-discovers disc folders later, so this is the only place the offer runs for them). With `only`, keep just the image whose FLAC is `only`.
  - No image found: return `[]` silently, so folders without cues see no change at all.
  - **When the offer is not made (returns `[]`, the folder goes on to A's virtual tracks):**
    - `proc.args.rename_only` or `proc.args.edit_only`: those modes never change audio, so no offer.
    - `proc.args.dry_run`: no prompt; print `  [DRY RUN] Cue image found: <flac name> (<n> tracks); you would be offered a split` and go on with virtual tracks.
    - `auto_yes`: the new prompt returns `False`, like `confirm_vinyl_split` (`interactive/__init__.py:123-125`), because a split moves the user's files.
      Print `  Cue image found: <name>; not splitting under --yes (run without it to be offered a split)`.
  - Otherwise ask once per folder: new `InteractivePrompts.confirm_cue_split(self, folder_name: str, images: list[tuple[str, int]]) -> bool` (append to `interactive/__init__.py`).
    It copies `confirm_vinyl_split` (`if self.auto_yes: return False`), prints `Cue image(s) found in <folder_name>:` and one `  <flac name> → <n> tracks` line per image,
    then `self._prompt_choice("Split into per-track FLACs? [y/N]:", {"y": True, "yes": True, "n": False, "no": False}, default=False)`.
    One answer covers every image in the folder (and its disc subfolders).
  - Declined: return `[]`; the folder goes on to A's virtual-track flow.
  - Accepted: for each image, **first** check that `<image folder>/.cue_image/` has no file with the same name as the original `.flac` or `.cue`. If it does, log an error,
    skip that image (it falls back to virtual tracks), and write nothing. Otherwise `split_image(sheet, flac_path, <image's folder>)` into the same folder as the image,
    and only after every track of that image is written, `mkdir(<image folder>/.cue_image, exist_ok=True)` and `Path.rename` the original `.flac` + `.cue` into it.
    If that move fails, delete the new outputs (so the next discovery doesn't see both) and log an error; the image falls back to virtual tracks.
    `.cue_image/` is what "ignore the original" means on disk: discovery (`iterdir`) and the recursive scan (filter below) never look inside it, so the original is ignored in this run
    and later runs, and the user can undo the split by moving the two files back.
  - A `split_image` error goes to `proc.stats.errors`; that image keeps its originals and falls back to virtual tracks. Other images in the folder are unaffected.
- **Hooks** (the only `processor/` lines that know about the splitter; the import is local, `import cue_splitter`, so `processor/` has no module-level import of it):
  - `ID3Processor._process_folder` (`processor/__init__.py:146`), as the first line, before `_discover_audio_files` (:147): `cue_splitter.offer_split(self, folder_path)`.
    The return value is not needed: `_discover_audio_files` on the next line **is** the re-read of the folder after the split, and it sees the new track files and no longer sees the moved original.
  - `process_single_file` (`processor/dispatch.py:95`), right after `af` is built and before the `rename_only` branch:
    `new = cue_splitter.offer_split(proc, str(Path(file_path).parent), only=file_path)`. If `new` is non-empty, build an `AudioFile` per path the same way as `af`
    (or `discover_audio_files` on the parent filtered to `new`, which also sorts them) and call `process_files(proc, those)`, then return. The original path is not processed.
  - No CLI flag, no `AppArgs` field, no `main.py`/`config.py` change. Existing `Namespace` test fixtures need nothing, because the hook reads only `dry_run`/`rename_only`/`edit_only`, which they already have.
  - Existing tests: folders in existing tests have no `.cue`, so `offer_split` returns `[]` without prompting. The `prompts` `Mock` fixtures would return a truthy `Mock` from an unstubbed `confirm_cue_split`, but it is never reached without a cue.
- `_process_recursive` (`processor/__init__.py:120-134`) collects `str(audio_file.parent)` from `rglob` into `folders_to_process`. Before the sort, add one filter:
  drop any folder where a part of `Path(f).relative_to(base)` starts with `"."`. That keeps `.cue_image/` (and other hidden folders) from being processed again.
  The non-recursive path uses `iterdir` on the folder only, so it never enters `.cue_image/`.
- After splitting, `_process_folder` goes on to discovery (the re-read), and the existing multi-file flow takes over (ACR on real files). There are no cues left in the folder, so §3 does nothing there.
  If the split was declined, discovery finds the image and cue, and §3 expands them into virtual tracks.
- Tests `tests/test_cue_splitter.py`: generate a 3-s stereo 16-bit FLAC with `soundfile.write` (a ramp signal, so boundaries are checkable) and a 3-track cue (`00:00:00`, `00:01:00`, `00:02:00`).
  Check that the summed frame counts equal the source; the first/last sample of each output equals the source at the boundary; `subtype == "PCM_16"`; tags and a picture are copied and `TITLE`/`TRACKNUMBER` come from the cue;
  originals end up in `.cue_image/`; a forced write error removes the partial outputs and leaves the originals; `_process_recursive` skips a `.cue_image/` subfolder.
  `offer_split` cases, with a `prompts` Mock whose `confirm_cue_split` returns `True`/`False`:
  - accepted: `_process_folder` on the folder ends up discovering 3 real track files and not the original (assert on the files passed to `_process_files`, patched);
  - declined: the folder stays as is and discovery returns 3 virtual tracks (§3);
  - not offered (`confirm_cue_split` never called) under `dry_run` (and nothing written), `rename_only`, `edit_only`, and in a folder without a cue;
  - real `InteractivePrompts(auto_yes=True).confirm_cue_split(...)` returns `False`;
  - single-file path: `process_single_file` on the image with the offer accepted calls `process_files` with the 3 new files.

## Out of scope (one line each)
- Embedded `CUESHEET` (Vorbis comment or FLAC metadata block, readable via mutagen) when there is no external `.cue`.
- Non-FLAC images (`.ape`, `.wv`, `.wav`): `.wav` is supported by `ID3Handler` neither for reading nor for writing (`SUPPORTED_EXTENSIONS`, `id3_handler/__init__.py:24`: mp3/flac/m4a/wma/ogg).
- `flows.md` diagram update (`flows.md`, mermaid): add an "expand cue image" node after `DiscoverFiles`, and an "offer cue split → split + re-read" decision node before it in `ProcessFolder`, when this lands.
- Pair rename under `--rename-only`; multi-disc reorganize of a folder holding a cue image.
- Deduping the two near-identical filename generators (`utils.generate_expected_filename` vs `folder_manager/naming.generate_filename`).
