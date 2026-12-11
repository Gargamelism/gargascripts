# Roman-numeral position fixes + surfacing unparsed Discogs positions

> Paths relative to `gargascripts/python/id3_manager/`. Verified 2026-12-11.
> Baseline: `.venv/bin/python -m pytest -q` → 682 passed, 2 skipped.

## Context
Roman-numeral position support (uncommitted, `discogs_client/parsing.py`) has bugs:
- `_RE_ROMAN_NUMERAL` matches `""` (every group optional) → empty position becomes `"0"` → `parse_position` → `(0, 1)`.
- Regex is `IGNORECASE` but `roman_values` is uppercase-only → `"iv"` → `"0"`.
- `parse_release` overwrites `position` with the converted value, so `DiscogsTrack.position` loses the raw `"IV"`.

More broadly, `parse_position` returns `(None, None)` silently for unknown formats (`3a`, `DVD1`, `CD1.5`, `I-1`…), and downstream:
- `processor/matching.py:150` / `:200` drop the release from candidates when the matched track has no `track_number` → user sees "No Discogs match" (false).
- `processor/matching.py:36-41` treat a matched-but-unnumbered track as not found → `dispatch.py:200` prompts "Track not found in release", per file.
- Manual-URL paths (`matching.py:182`, `:243`) let it through to `prompt_missing_fields`, which asks "Track #" with no hint that Discogs had a position.

## Execution order / parallelism
- **Step 0 (sequential, 1 line):** add `DiscogsRelease.unparsed_positions` to `models.py` (§2, first bullet). Everything else only reads it.
- **Then in parallel — three independent tracks, disjoint files:**
  - **Track A** — `discogs_client/parsing.py` + `tests/test_discogs_client.py`: §1, §2.
  - **Track B** — `interactive/display.py` + `tests/test_interactive_extra.py`: §3.
  - **Track C** — `processor/matching.py` + `tests/test_main_extra.py`: §4, §5 (same file → one developer, §4 before §5).
- **Finally:** full test run.

## Changes

### 1. Roman numerals — `discogs_client/parsing.py`
- Regex: require non-empty with a lookahead: `^(?=[IVXL])(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$`, keep `IGNORECASE`.
- `parse_roman_numeral_position(roman) -> int`: iterate over `roman.upper()`; return `int` (not `str`).
- Move roman handling into `parse_position` as a branch after `_RE_SIMPLE_TRACK`: returns `(value, 1)`.
- Delete the rewrite in `parse_release` (lines 117-118) so `DiscogsTrack.position` keeps the raw value.
  No production code reads `.position` (only tests), so this is safe.
- Sketch of `parse_position` after the change (order matters: disc-track, CD, vinyl, simple, **roman**, else `(None, None)`):
  ```
  ...simple_match → (int, 1)
  if _RE_ROMAN_NUMERAL.match(position): return parse_roman_numeral_position(position), 1
  return None, None
  ```
  The `if not position` guard at the top already returns `(None, None)` for `""`; the lookahead is still needed
  because `is_roman_numeral_position` is public and tested directly.
- Conflict check: `_RE_VINYL` requires letter+digits, so `"I"`, `"V"`, `"X"`, `"L"` (bare letters) never hit the vinyl branch.
  In a vinyl release, roman rows go to `non_vinyl_tracks` → `parse_position` → `(n, 1)` (same collision class as
  the existing out-of-scope "mixed vinyl" item; not fixed here).

### 2. Record unparsed positions — `models.py`, `discogs_client/parsing.py`
- `DiscogsRelease.unparsed_positions: List[str] = field(default_factory=list)`.
- In `parse_release`, after the `sequential_number` loop (line ~197):
  `unparsed = [t.position for t in tracklist if t.track_number is None]`, passed as
  `unparsed_positions=unparsed` to the `DiscogsRelease(...)` constructor at line ~209. Covers both the vinyl and non-vinyl branches.
  Empty positions are included (shown as `""`) — they also end in manual entry.
- Logging: add `import logging` / `logger = logging.getLogger(__name__)` (same pattern as `discogs_client/__init__.py:3,14`).
  **Decision: `logger.debug`, not `warning`.** `main.py:186` sets `basicConfig(level=INFO)`, and `parse_release` runs for
  every search result, so a warning would print a line per candidate and duplicate §3's display. Message:
  `logger.debug("Discogs %s %s: unparsed positions %s", "master" if is_master else "release", data.get("id"), unparsed)` when non-empty.
- No serialization concerns: `DiscogsRelease` is only built in `parse_release` and tests (no `asdict`/cache round-trip), and the
  field has a default, so all existing test constructors keep working.

### 3. Show it in the candidate list — `interactive/display.py:show_discogs_candidates`
After the `Tracks: …, Discs: …` line, if `release.unparsed_positions`:
`  ⚠ Unparsed positions (N): 3a, 3b, DVD1…` (yellow, first 5 then `…`).
- Exact form, matching the surrounding 6-space indent and existing color helper (`ui._c`, cf. `display.py:161`):
  ```
  shown = ", ".join(p or '""' for p in release.unparsed_positions[:5])
  more = "…" if len(release.unparsed_positions) > 5 else ""
  print(f"      {ui._c('yellow', f'⚠ Unparsed positions ({len(...)}): {shown}{more}')}")
  ```
- Only reached in interactive mode: `show_discogs_candidates` returns `0` before printing when `ui.auto_yes` (line 87).

### 4. Stop dropping matched-but-unnumbered tracks — `processor/matching.py`
- Lines 150 and 200: condition becomes `if track:`.
  Then stable-sort `matchable_releases` so releases whose matched track *has* a number come first —
  preserves `--yes` behavior (auto-picks index 0) whenever a parseable release exists.
  `matchable_releases.sort(key=lambda rt: rt[1].track_number is None)` — `list.sort` is stable, so Discogs' relevance order
  is kept within each group. Apply after the loop at line 151 and after the loop at line 201 (both build the list).
  Line 182 (manual URL) builds a single-element list; no sort needed (and `track` may be `None` there — existing behavior).
- Lines 36-41, pseudocode:
  ```
  track = match(release, acr_result.title)
  if (not track or track.track_number is None) and af.current_tags.title:
      fallback = match(release, af.current_tags.title)
      if fallback and (fallback.track_number is not None or not track):
          track = fallback          # prefer a numbered fallback; never replace a match with None
  if track:
      ...existing body unchanged...
  ```
  A matched-but-unnumbered track now goes to `prompt_missing_fields` instead of "Track not found in release" (`dispatch.py:200`).
  `match_track_to_release` call counts are unchanged, so existing `side_effect=[...]` mocks
  (e.g. `test_main_extra.py:1683`, `test_main.py:596`, `:739`) still line up.
- `--yes` with an unnumbered track: `prompt_missing_fields` auto-skips with "Missing required fields" (`interactive/search.py:150-156`) —
  same end result as before (file skipped), but now the reason is accurate and the §5 hint precedes it.
- Vinyl split interplay: if `has_vinyl_discs` and the user answers "no split", `_track_position` returns
  `track.sequential_number` (line 25) — the unnumbered track gets a number and no prompt happens. Hence §5 keys on the
  *proposed* number, not `track.track_number`.

### 5. Hint before the manual prompt — `processor/matching.py`
New helper `_warn_unparsed_position(proc, track, release)`: if `track.track_number is None`, print
`  Discogs position "3a" not understood — tracklist order: #7 of 12`
(using `track.sequential_number` and `len(release.tracklist)`). Call it right before the
`prompt_missing_fields` calls at lines 61 and 281.
`prompt_missing_fields`'s signature stays unchanged — tests mock it as `lambda m, f: m`.
- Placement: module-level, next to `_track_position` (line 14), same `(proc, ...)` style.
- Guard: `if track is None or track.track_number is not None: return` (line 281 can be reached with `track=None` via manual URL
  with no title match — no hint then).
- Call sites: `if proposed.track_number is None: _warn_unparsed_position(proc, track, release)` immediately before line 61 and line 281
  (so the vinyl-"no split" case from §4, which fills `track_number` from `sequential_number`, prints nothing).
- Output via `proc.prompts.print(...)` (plain text, no `_c`): the `prompts` fixture is a `Mock`, so a `_c` call would return a Mock
  and break string assertions; `InteractivePrompts.print` already respects `quiet` (`interactive/__init__.py:62`).
- Empty position renders as `Discogs position "" not understood — …` — acceptable, no special case.
- Not called at the ACR-only `prompt_missing_fields` calls (lines 98, 164) — no Discogs track there.

## Tests

### `tests/test_discogs_client.py` (Track A)
Existing classes: `TestIsRomanNumeralPosition` (line 400), `TestParseRomanNumeralPosition` (line 412); imports at line 11 already include both.
- Update the uncommitted `TestParseRomanNumeralPosition` to expect ints (`== 4`, `== 9`).
- `TestIsRomanNumeralPosition`: `""` → False; `"iv"` → True; `"A1"`, `"3a"` → False.
- `TestParseRomanNumeralPosition`: `"iv"` → 4, `"XL"` → 40, `"XCIX"` → 99.
- `TestParsePosition`: `"IV"` → `(4, 1)`, `"iv"` → `(4, 1)`; existing `""` → `(None, None)` still passes (currently it does only because the roman branch isn't in `parse_position` — guards the regression).
- `parse_release`:
  - positions `I, II, III` → track numbers 1-3, disc 1, `position` stays `"II"` etc., `unparsed_positions == []`.
  - one track with `position=""` → `track_number is None`, `disc_number is None`, listed in `unparsed_positions`.
  - positions `1, 2, 3a` → `unparsed_positions == ["3a"]`.

### `tests/test_main_extra.py` (Track C)
Reuse helpers: `_proc(config, args, prompts)`, `_af(...)`, `_match_release(track_number=None)` (line 1665), and the `prompts`
fixture (line ~70: `print`, `prompt_missing_fields` (`lambda m, f: m`), `handle_no_discogs_match`, `handle_track_not_in_release` are Mocks).
Cached-release tests go next to `TestMatchTrackFromCachedReleaseFallbackTitle` (line ~1678, calls `p._match_track_from_cached_release(af, release, acr)`).
Search-flow tests call `p._search_and_match_discogs(af, acr)` (shim at `processor/__init__.py:298`); mock `p.discogs_client.find_best_release` / `match_track_to_release`, set `prompts.show_discogs_candidates.return_value = 0`.
- Search flow: one release whose matched track has `track_number=None` → `show_discogs_candidates` is called with it (not `handle_no_discogs_match`).
- Ordering: releases `[unnumbered, numbered]` → `show_discogs_candidates` receives `[numbered, unnumbered]`.
- Cached release: matched track with `track_number=None` → `prompt_missing_fields` called, `handle_track_not_in_release` not called, hint printed via `prompts.print`.
- Hint not printed when `track_number` is set.
- Fallback: first match unnumbered, fallback returns `None` → first match kept (proposed title == first track's title).
- Fallback: first match unnumbered, fallback numbered → fallback used.

### `tests/test_interactive_extra.py` (Track B)
Add to `TestShowDiscogsCandidates` (line 112) using the non-auto `p` fixture (line 32, `InteractivePrompts(no_color=True)` — so `_c` returns plain text; `pay` is auto-yes and returns before printing),
`patch("builtins.input", return_value="s")` and `capsys`. Build a release via `self._releases(1)` and set
`unparsed_positions=["3a", "3b", "DVD1", "x", "y", "z"]` → assert `"Unparsed positions (6): 3a, 3b, DVD1, x, y…"` in output.
- `show_discogs_candidates` prints the unparsed-positions line when present, and doesn't otherwise.

Run `.venv/bin/python -m pytest -q` — all pass.

## Out of scope (follow-ups)
- **Use tracklist order for the whole release**: when a release has unparsed positions, offer once per release
  "number by tracklist order?" (like `confirm_vinyl_split`) and use `sequential_number`. This removes per-track manual entry entirely.
- `_RE_DISC_TRACK` throws away the `.N` sub-index (`1-2.1` and `1-2.2` both become track 2).
- Vinyl releases with non-vinyl rows (`DVD1`, plain `1`) mixed in collide with A1.
- `get_release`/`get_master` network errors look like "no match".
