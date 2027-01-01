# Align id3_manager with the coding standards

Refactor only, with no behavior change. One commit per phase, full test suite after each.

**Baseline (2026-12-26):** 772 passed, 2 skipped; 97% coverage including tests, 95% for source only. Python 3.12, so `StrEnum` and `match` are available. Line numbers refer to commit `c8505d4` and will shift as phases land.

## How to run it

- Work on a branch.
- Phases run **in order**: 1 → 2 → 3 → 4 → 5. They touch the same files.
- Inside a phase, the lettered groups touch different files and can be done **in parallel**, unless marked otherwise.
- Gate for each phase: `python -m pytest -q` passes. In Phases 2–4, no existing test may be edited to make it pass.
- After Phases 3 and 5, also run `python main.py <album> --dry-run` on a copy of an album.

## Phase 1: cover the gaps first

Tests only. Reuse the fixtures and helpers already in each file.

### 1A. Discogs: `tests/test_discogs_extra.py`

Use the `client` fixture (18), `_make_resp` (26), `_release_data` (35). Patch `_respect_rate_limit` so nothing sleeps.

- `TestGetMaster`, modelled on `TestGetRelease` (147):
  - success: `is_master is True`, URL ends in `/masters/99`, `timeout=15`
  - 404: `None` and a WARNING containing `not fetchable (404)`
  - 500 and `RequestException`: `None` and an ERROR
- Add the same log-level checks to the existing `get_release` 404/500 tests. Both return `None`, so only the log tells them apart.
- `TestGetEntity.test_dispatches_by_kind`, parametrized: the right getter is called once with the id, the other is not called, and the result is passed through.
- Values nothing asserts today: low quota sleeps at 5 but not at 6; a match score of exactly 70 is rejected and 71 is accepted (patch `discogs_client.fuzz.token_sort_ratio`).
- `parse_release` with a `type_: "heading"` row: it is not a track, and later tracks carry its title (`parsing.py:103,122`).
- Fix `test_no_header_does_not_crash` (96): `_make_resp` turns `{}` into the default header, so it tests nothing. Set `resp.headers = {}` afterwards, start at 17, assert it stays 17.

### 1B. ACRCloud: `tests/test_acrcloud_extra.py`

Patch `acrcloud_client.time.sleep` and `client._call_api`.

- `test_waits_an_hour_and_retries_on_limit`: responses `[3003, 3003, ok]` give the result, sleeps `[3600, 3600]`, 3 API calls with the same snippet path, and one export.
- `test_interrupt_during_limit_wait_propagates`: sleep raises `KeyboardInterrupt`; it propagates and the snippet file is deleted.
- `test_returns_none_after_final_timeout`: 4 `recognize` calls, sleeps `[2, 2, 2]`, returns `None`.

**Trap:** the limit wait has no maximum. Use a `side_effect` list, never `return_value`, or the test loops forever. A list that is too short is swallowed and returns `1`, so always assert the call count.

### 1C. Processor: `tests/test_main_extra.py`

- `TestVinylSplit`, for `_track_position()` (`matching.py:13`). Use `_match_release` (1667) with `has_vinyl_discs=True`, `total_discs=2`, and a track with number 1, disc 2, sequential number 9. Set `confirm_vinyl_split.return_value` explicitly, because a bare Mock is truthy.
  - yes gives `(1, 2, 2)`; no gives `(9, None, None)`
  - the answer is asked once per release, for both yes **and no**; a different `release_id` asks again
- Extend `TestProcessFolderMultiDisc` (543), for `processor/__init__.py:202-208`. Use the real `FolderManager` and folders `Disc 1`, `Disc 2`. Avoid `cd1`: on a case-insensitive disk `CD1` already exists.
  - after a rename, discovery and `_process_disc` get the new paths
  - `--dry-run` renames nothing and uses the old paths
  - a failed rename uses the old path and records no error (current behavior)
  - a disc folder without audio is skipped
- `discover_audio_files`: a file with no track number sorts after track 998 (`finalize.py:208`).

### 1D. Cue: `tests/test_cue_flow.py::TestApply` (178)

- Tracks without a proposal are not written (`cue.py:46`)
- `--no-file-rename` writes tags but keeps both names (82)
- Tag write fails and the cue restore fails too: one error naming both (112-113). Patch `processor.cue._write_atomic` with `[None, OSError("disk full")]`.
- No album artist: tags written, no rename prompt (124)
- FLAC rename blocked by an existing target: one error, both names and the cue's `FILE` line unchanged (146)
- Rewriting the renamed cue's `FILE` line fails: both files renamed, one `Failed to write cue` error (159-161)

### 1E. Prompts: `tests/test_interactive.py`, `test_interactive_extra.py`, `test_skipped_files.py`

- `handle_edit_track`: `"bad"` and `"999"` each print "Invalid selection" once (one parametrized test)
- `edit_collision_files`: same
- `review_skipped_files`: same; and `["a", "g", "Jazz", "x", "d"]` sets the genre on every file, leaves `current_tags` alone, and returns to the menu
- Edit menus: `n`/`N` and `d`/`D` set different fields. No test selects `N`, `d` or `D` today.
- `confirm_vinyl_split` and `confirm_cue_split`: `y` is True, empty is False; `--yes` is False without asking
- `show_file_comparison`: a proposed value over 40 characters is cut to 37 plus `...` (`display.py:71`); use `no_color=True`, since color codes count toward the length
- Fix `TestEditTrackFields.test_empty_input_keeps_existing` (`test_interactive_extra.py:441`): it hits the conflict prompt and never edits a field. Use a plain `_af()` with `["t", "", "x"]`; the title stays "Song", with 3 inputs and no "updated".

### 1F. The rest

- `tests/test_onedrive_sync.py`: the default sync timeout is 600 s (120 × 5)
- `tests/test_id3_handler_extra.py::TestReadTagsDispatch` (868): `.ogg` reaches `_read_ogg_tags`

**Not in Phase 1:** gaps in lines this plan doesn't change, such as sparse MP3/WMA writes, `naming.py:94`, and short reads in `cue_splitter.py:110`.

## Phase 2: constants, enums, literals

Constants live in the module that uses them. Enums that describe a user's choice go in `models.py`, next to `ConfirmAction` and the others.

**Do 2A first**; 2B–2F then run in parallel; **2G last**, since it edits files from 2A, 2D and 2F.

### 2A. `models.py`

```python
class ForceOverrideAction(StrEnum):  ACCEPT="accept"  EDIT="edit"  DECLINE="decline"
class EditBase(StrEnum):             IDENTIFICATION="identification"  EXISTING="existing"
class MissingFieldsAction(StrEnum):  EDIT="edit"  SKIP="skip"

AudioFormat.extension -> str         # property, f".{self.value}"
```

- They must be `StrEnum`: existing tests mock `_prompt_choice` with the raw strings.
- Leave the existing action enums as plain `Enum`. Two tests feed them raw strings that match nothing today (`test_main.py:73`, `test_main_extra.py:678`) and would start matching.
- `AudioFormat` stays `(str, Enum)`: tests compare it with raw strings.
- `utils.py` must not import `models` at runtime (cycle).
- Test in `tests/test_models.py`: `extension` for each format.

### 2B. `acrcloud_client.py`

| Constant | Value | Replaces |
|---|---|---|
| `SUCCESS_CODE` | 0 | 199; keep `!=`, since a missing status is `None` |
| `REQUEST_TIMEOUT_SECONDS` | 15 | 44; keep `self._timeout`, a test reads it |
| `SEGMENT_SECONDS` | 15 | 50 |
| `MAX_ATTEMPTS` | 4 | 221 |
| `RETRY_DELAY_SECONDS` | 2 | 253, 260 |
| `MAX_SCORE` | 100 | 216 |
| `IDENTIFY_PATH` | `/v1/identify` | 147, 181 |

Keep `GENERAL_ERROR_CODE`, `LIMIT_EXCEEDED_CODE` and `ONE_HOUR_IN_SECONDS` as they are; tests import from here.

### 2C. `discogs_client/`

| Constant (`__init__.py`) | Value | Replaces |
|---|---|---|
| `REQUEST_TIMEOUT_SECONDS` | 15 | 71, 85, 108 |
| `RATE_LIMIT_PER_MINUTE` | 60 | 36, 47 |
| `RATE_LIMIT_WAIT_SECONDS` | 60 | 46 |
| `LOW_QUOTA` | 5 | 44; keep `<=` |
| `MIN_REQUEST_INTERVAL_SECONDS` | 1.0 | 41, 42 |
| `MAX_CANDIDATES` | 5 | 136 |
| `MIN_MATCH_SCORE` | 0.7 | 196; keep strict `>` |
| `MAX_FUZZ_SCORE` | 100 | 191 |
| `http.HTTPStatus.NOT_FOUND` | 404 | 91, 113; `get_release` and `get_master` now share `_fetch()` and one 404 warning text |

In `parsing.py`:

- `class TracklistRowType(StrEnum): HEADING="heading"  TRACK="track"` for 103 and 122. A missing `type_` still counts as a track.
- `SIDES_PER_DISC = 2` and `side_to_disc(side: str) -> int`, used at 71 and 159. The two formulas are identical and both get an uppercase side. Share only the formula: the code around it numbers tracks differently.
- Test in `tests/test_discogs_client.py`: `side_to_disc` gives 1, 1, 2, 2 for A, B, C, D.

### 2D. Extensions: `id3_handler/__init__.py`, `cue_sheet.py`, `cue_splitter.py`, `processor/cue.py`

- `ID3Handler.read_tags` (42): look the handler up with `tag_handler_for()` (see 4A). The unsupported-format warning still prints the extension.
- `SUPPORTED_EXTENSIONS` (24): use `fmt.extension`.
- `cue_sheet.py`: add `CUE_EXTENSION = ".cue"` for 351; use `AudioFormat.FLAC.extension` at 352.
- `cue_splitter.py:36-37` and `processor/cue.py:125`: the same two names.
- Leave `format="FLAC"` (`cue_splitter.py:112`): that is a soundfile format name, not an extension.

### 2E. Prompts: `interactive/`

- `__init__.py`: `YES_NO_CHOICES = {"y": True, "yes": True, "n": False, "no": False}` replaces five copies (119, 131, 148, 235, 249). `confirm_force_override` returns `ForceOverrideAction` values.
- `editing.py`: `EditBase` at 196-204; `CANCEL_KEY = "c"` (30, 59); `DONE_KEY = "x"` (102, 231); `class SkippedMenuKey(StrEnum): ALBUM="a"  DONE="d"` (155, 157)
- `search.py:164`: `MissingFieldsAction`
- `display.py`: `class CandidateMenuKey(StrEnum): MANUAL_URL="u"  MANUAL="m"  SKIP="s"  QUIT="q"` (120-126), in prompt order. Menu labels and prompts here and in `editing.py` are built from the key names; the printed text must not change. Plus:

| Constant | Value | Replaces |
|---|---|---|
| `RULE_WIDTH` | 60 | 20, 91, 157, 159 |
| `LABEL_WIDTH`, `VALUE_WIDTH` | 14, 22 | 56, 57, 72 |
| `TRUNCATE_LEN`, `ELLIPSIS` | 40, `"..."` | 59-71; `TRUNCATE_LEN` moves to module level, and `- 3` becomes `- len(ELLIPSIS)` |
| `MAX_UNPARSED_SHOWN` | 5 | 101, 102 |
| `MAX_GENRES_SHOWN` | 3 | 107 |
| `PROGRESS_BAR_WIDTH` | 30 | 145 |
| `MAX_SUMMARY_ITEMS` | 10 | 170-179 |

Keys that appear once, in a lookup table that already maps them to a name (`"r": ConfirmAction.REVIEW`, the edit-menu `fields` tables), stay literal. The table is the definition. Never lowercase the edit-menu keys.

### 2F. `processor/finalize.py`, `folder_manager/naming.py`, `onedrive_sync/__init__.py`

- `sync_results.py`: `CommitResult.unchanged: bool = False`, set by `naming.py` when a file or folder already has the right name; `finalize.py:111` checks it instead of comparing the message text. The messages must not change; two tests assert them.
- `finalize.py:208`: `UNNUMBERED_TRACK_SORT_KEY = 999`; keep `or`, since track 0 also sorts last.
- `onedrive_sync`: `DEFAULT_TIMEOUT_SECONDS = 120` (33) and `SYNC_TIMEOUT_MULTIPLIER = 5` (80). An explicit `timeout` is still not multiplied.

### 2G. Values shared across modules

| Constant | Defined in | Replaces |
|---|---|---|
| `UNICODE_FORM = "NFC"` | `utils.py` | `folder_manager/naming.py:19`, `onedrive_sync/__init__.py:53`, `processor/__init__.py:92` |
| `SECONDS_PER_MINUTE = 60` | moves from `cue_sheet.py:15` to `utils.py` | `models.py:249`; `cue_sheet.py` imports it |
| `DEFAULT_REMOTE = "onedrive:"` | `onedrive_sync/__init__.py` | 31 there, `main.py:149-150` |
| `DEFAULT_RCLONE_PATH = "/opt/homebrew/bin/rclone"` | `onedrive_sync/__init__.py` | 39 there, `main.py:157` |
| `MIN_DISC_FOLDERS = 2` | `folder_manager/disc.py` | 44, 69 |
| `MIN_CUE_TRACKS = 2` | `cue_sheet.py` | 362 there, `processor/dispatch.py:109` |

- `SECONDS_PER_MINUTE` can't stay in `cue_sheet.py`: `cue_sheet` imports `models`, so the reverse import would be a cycle. `models` already imports `utils`.
- The `--help` text must read the same as before.
- Tests keep their literal values, so they still catch a changed constant.

## Phase 3: `match`/`case`

**Trap:** a bare name in `case` captures instead of comparing. Always use a dotted name, such as `case CandidateMenuKey.SKIP`.

The four edits are independent.

- **3A. `matching.py:237-269`**, `match selected`:
  - `SKIP` and `MANUAL` return, as now.
  - `MANUAL_URL`: failures add the file to `skipped_files` and return. Success continues to line 271.
  - `case _:` is `release, track = matchable_releases[selected]`. `0` is a valid index, so no truthiness checks.
- **3B. `display.py:120-134`**, `match choice.lower()`: four cases, `QUIT` still calls `sys.exit(0)`. No `case _`; the number parsing stays after the `match`.
- **3C. `editing.py:155-162`**, `match choice`: `DONE` returns; `ALBUM` edits and `continue`s the loop. The number parsing stays after it.
- **3D. `interactive/__init__.py:216-223`**, `match choice`: `ACCEPT` returns True, `DECLINE` returns False, `EDIT` edits and loops again.

Leave as `if`:

- single checks (`CANCEL_KEY`, `DONE_KEY`, `EditBase.EXISTING`, `MissingFieldsAction.SKIP`)
- chains that test conditions rather than one value: `main.py` path checks, the `parse_position()` regexes, the `"title" in missing` series (`search.py:170-188`)

## Phase 4: dependency injection

New arguments are optional; `None` means "build the default". Write `x if x is not None else Default()`, always in the body, never in the signature. Existing tests stay untouched; new tests inject fakes.

### 4A. `id3_handler/`

```python
# tag_handlers/__init__.py
def default_tag_handlers() -> dict[AudioFormat, TagHandler]        # all five formats

# __init__.py
ID3Handler.__init__(self, writer=None, tag_handlers: Optional[Mapping[AudioFormat, TagHandler]] = None)
```

- The `TagHandler` Protocol already exists. The handlers hold no state, so one shared instance each is safe.
- `tag_handler_for(file_path) -> Optional[TagHandler]` replaces the ten `_read_<fmt>_tags` / `_write_<fmt>_tags` methods and the lookup by name in `backup.py:36`. Tests patch the handler classes instead.
- A given map replaces the whole default. Tests pass `{**default_tag_handlers(), AudioFormat.MP3: fake}`.
- Test in `tests/test_id3_handler.py`: a fake MP3 handler receives the read and the write; the other formats keep their defaults.

### 4B. `cue_splitter.py`: dropped

No injected tag handler. Only a test used it, and the module works on real FLAC files anyway.

### 4C. `discogs_client/__init__.py`

`DiscogsClient.__init__(self, user_token: str, session: Optional[requests.Session] = None)`

- An injected session still gets the auth and user-agent headers. Keep the public `session` attribute; `one_off/chopin_tagger.py` uses it.
- Test in `tests/test_discogs_client.py`: an injected session is used for the request and has both headers.

### 4D. `processor/__init__.py`

```python
def __init__(self, config, args, prompts, onedrive_sync=None, *,
             id3_handler: Optional[ID3Handler] = None,
             folder_manager: Optional[FolderManager] = None,
             acr_client: Optional[ACRCloudClient] = None,
             discogs_client: Optional[DiscogsClient] = None)
```

- Concrete types, no new Protocols: each has one implementation.
- An injected client is used even with `--skip-*` flags or no credentials. An injected `folder_manager` is used as is, and `onedrive_sync` only feeds the default one.
- Keep the attribute names and keep them writable; tests replace them after construction.
- Test in `tests/test_main.py`: each injected object is the one stored; with nothing injected, the existing init tests cover the defaults.

## Phase 5: finish the injection, migrate tests

Sequential: 5A, then 5B, then 5C, in one commit.

### 5A. Source

```python
# processor/__init__.py
def __init__(self, args, prompts, *, id3_handler: ID3Handler, folder_manager: FolderManager,
             acr_client: Optional["ACRCloudClient"], discogs_client: Optional["DiscogsClient"])

# main.py
def build_acr_client(config: AppConfig, args: AppArgs) -> Optional[ACRCloudClient]
def build_discogs_client(config: AppConfig, args: AppArgs) -> Optional[DiscogsClient]
```

- **`None` changes meaning:** the client arguments are now required, and `None` means the lookup is off.
- `config` leaves `ID3Processor`; nothing reads it after construction. `onedrive_sync` leaves too: `main.py` passes it to `FolderManager`.
- The builders keep the exact conditions from `processor/__init__.py:55,64`, including `config.get(...)`. One test runs `main()` with an empty config.
- Build in `main()` where `ID3Processor` is created now (265-275): after the `--rename-only`/`--edit-only` flags and credential checks. `--sync-only` still exits before that.
- `processor/__init__.py` imports the two client classes under `TYPE_CHECKING` only and drops `LibrosaHandler`. It keeps importing `ID3Handler`, whose class methods it uses.
- `main.py` now really uses `ID3Handler`, so its `noqa` comment goes. Tests patch `main.ID3Handler`, so the import stays.
- The `ID3Handler` and `DiscogsClient` arguments from Phase 4 **stay optional**. Requiring them would break both `one_off/` scripts and gain nothing.

### 5B. Tests

Add `tests/helpers.py`:

```python
def make_processor(args, prompts, **overrides) -> ID3Processor
# defaults: ID3Handler(), FolderManager(), acr_client=None, discogs_client=None
```

Import it with `from tests.helpers import make_processor`, after the existing `sys.path.insert` line. Two edits are uniform enough for search and replace: 36 of the 37 calls in `test_main.py`, and all 94 `_proc(config, args, prompts)` callers in `test_main_extra.py`, which call `make_processor` directly.

| File | Change |
|---|---|
| `test_main.py` | 37 direct calls use the helper; see below for the init tests |
| `test_main_extra.py` | delete `_proc` (97); its callers use `make_processor`; update the three `capture_init` fakes (1586, 1609, 1651) to `(a, prompts, **kwargs)` |
| `test_skipped_files.py` | 3 calls (123, 144, 243) |
| `test_cue_flow.py` | 2 calls (65, 262) |
| `test_cue_splitter.py` | 1 call (105) |

- Remove `config` parameters and fixtures that end up unused.
- `TestID3ProcessorInitialization` (`test_main.py:215`): the five client tests become tests of `build_acr_client` and `build_discogs_client`. Drop the two that only check that a handler and a folder manager exist. Keep the stats test. The injection test from 4D stays, using the helper.
- Add: `main()` with `--mirror-onedrive` gives the processor a folder manager that holds the sync object.

### 5C. Docs

- `flows.md:8`: `main.py` builds the collaborators, then `ID3Processor` receives them.
- `flows.md:47`: `search_release()` doesn't exist; it is `find_best_release()`.
- `CLAUDE.md`: `main.py` is the "CLI entry point, builds the clients".

## Decisions (made 2026-12-26)

- **Phase 5:** included.
- **`one_off/`:** the two tagger scripts are left alone. Every name and argument they use is kept.
- **Leftover magic values:** they get constants too, in 2G.
