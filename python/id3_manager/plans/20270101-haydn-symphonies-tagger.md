# Haydn symphonies: one-off tag and split into per-piece folders

## Decided: use the Dorati release, not Fischer
- Track lengths differ from your link (Fischer, 2002) by a median of 24s, up to 276s.
- They match Antal Dorati / Philharmonia Hungarica: median 3s, and only 2 of 404 are off by more than 15s.
- **Decision (2027-01-02):** use the Dorati master, https://www.discogs.com/master/1103389 ("The Symphonies", 1991).
- All 104 symphonies and 404 movements line up with it. Discogs' other 10 tracks are Symphonies "A" and "B" and the Sinfonia Concertante.
- **Update (2027-01-02):** those 10 files are now in the folder too, and match Discogs within 6s. The script handles all three pieces like any other, so the box is 107 pieces and 414 files.
- The two outliers: No. 86/3 (file 5:01, Discogs 6:55) and No. 56/4 (file 3:50, Discogs 4:07). No. 86/3 is worth a listen in case the file is cut short; neither blocks the script.

## Result
- `Haydn, Joseph/1991 - The Symphonies/Symphony No. 006 in D major 'Le Matin'/`
- `Joseph Haydn - Symphony No. 006 in D major 'Le Matin' - 01 - Adagio - Allegro.mp3`
- The top folder is renamed from `2002 - Symphonies (Complete)`, because 2002 is the Fischer year.
- Current location: `/Volumes/data_2/onedrive/Music/Haydn, Joseph/2002 - Symphonies (Complete)`. It holds 414 MP3s, with no subfolders, covers or other files.

## Tags
- Title: Discogs movement name without the roman numeral. Track: 1/4, 2/4 and so on within the piece. No disc number.
- **Title separators:** `Finale: Presto` becomes `Finale - Presto`, in the tag and the filename. Filenames can't hold `:`, and `main.py` would flag a title containing one on every later run. Your current names already use ` - `.
- **Album: the piece name.** With one shared album name, players would show 104 "track 1"s together. The box title then lives only in the top folder name.
- Artist: `Antal Dorati, Philharmonia Hungarica`. Album artist: `Joseph Haydn`. Year 1991, genre Classical. The existing composer tag stays.
- Composer stays `Haydn, Joseph` on all 414 files. Album artist is currently `Haydn, Joseph` too and is overwritten.
- No file has a disc number or cover art today, so nothing needs removing.
- All files also carry old ID3v1 tags. `write_tags` refreshes them and keeps the composer (tested on a scratch copy of No. 6/1).
- This also corrects Nos. 1 and 2, which have track totals of 414 and, for No. 2, the album name `x`.

## Script: `one_off/haydn_symphonies_tagger.py`
1. Options: `--music-root PATH`, `--dry-run`, `--yes`. Reuse `DiscogsClient`, `ID3Handler.write_tags`, `generate_filename` and `FolderManager`.
   - `--music-root` is required and is the composer folder (`…/Music/Haydn, Joseph`), so it stays valid after the top folder is renamed.
   - `--dry-run` prints everything and exits without prompting. Otherwise there is one confirmation for the whole run, which `--yes` skips.
   - Exit code is 0 on success, a declined prompt or nothing left to do, and 1 on any error.
   - Same start as `one_off/chopin_tagger.py`: `sys.path.insert(0, str(Path(__file__).parent.parent))`, then flat imports. Run it from the project folder, because `load_config()` reads `.env` from there.
2. Read symphony and movement numbers from both filename styles (`Symphony No. 006 … - 2.` and `H.I No.1 - 2.`).
   - Parse filenames, not title tags: a filename stays unchanged until the final move, so a rerun can still read it.
   - Strip the nickname, because some have a space inside the quotes (`' The Bear'`).
3. Group Discogs tracks by piece and number them from 1, since Discogs numbers them per CD.
   - `get_master(1103389)` puts the piece title in `DiscogsTrack.heading`. Group by the symphony number in it, in tracklist order.
   - Headings that don't match `HEADING_RE` must be exactly the three extra pieces, otherwise stop.
   - The extra pieces have no number, so they are identified by `ExtraPiece` instead, and named `Symphony 'A' in B flat major`, `Symphony 'B' in B flat major` and `Sinfonia Concertante in B flat major`. Their files have a third filename style (`FILE_STYLE_EXTRA`), including the typo `majorr`.
4. Build piece names from Discogs, zero-padded. This fixes filename errors such as "B fllat", No. 87 "A minor" and No. 93 "D minor" (both are major).
   - Lower-case the accidental and mode: `In E Flat Major` becomes `in E flat major`.
5. Where Discogs gives two nicknames ("Merkur" • "Mercury"), keep the one already in your filename.
   - Compare ignoring case, accents and punctuation, and use the Discogs spelling (`L'Impériale`, `Il Distratto`, `Drum-Roll`).
   - If exactly one side has a nickname, or none matches, stop.
6. Check everything before writing: stop if a file is unparsed, a movement is missing or duplicated, or a target exists.
   - List every problem, not just the first.
   - "A target exists" means the source and target are both there. Target only means that movement is already done.
7. For each piece: write tags, create the folder, move and rename. Stop on the first error. A rerun picks up what is left.
   - Work one file at a time: write its tags, then move it. A file in its piece folder is therefore always fully tagged.
8. Rename the top folder last.

### Constants
```python
MASTER_ID = 1103389
SOURCE_FOLDER = "2002 - Symphonies (Complete)"
TARGET_FOLDER = "1991 - The Symphonies"
ARTIST = "Antal Dorati, Philharmonia Hungarica"
ALBUM_ARTIST = "Joseph Haydn"
YEAR = 1991
GENRE = "Classical"
EXTENSION = ".mp3"
EXTRA_HEADINGS = {...}      # Discogs heading -> ExtraPiece; compare after strip()
EXTRA_FILE_NAMES = {...}    # filename piece text -> ExtraPiece

FILE_STYLE_A = r"^Haydn, Joseph - Symphony No\. (?P<n>\d{3}) in [^']+?(?:'(?P<nick>.+)')? *- (?P<m>\d)\. +.+\.mp3$"
FILE_STYLE_B = r"^Joseph Haydn - .+, H\.I No\.(?P<n>\d+) - (?P<m>\d)\. .+\.mp3$"
HEADING_RE = r'^Symphony No\. ?(?P<n>\d+) In (?P<k>[A-G])(?P<acc> Flat| Sharp)? (?P<mode>Major|Minor)(?P<nicks> ".+")?$'
```
Tested read-only on the real files and the live master: style A matches 398 files and style B matches 6. All 404 (symphony, movement) pairs equal the Discogs ones, all 30 nicknames resolve, and neither project sanitiser changes any title or piece name. The longest new filename is 110 bytes.

### Title rules, in order
1. Strip the ends (many Discogs titles have trailing spaces), then remove `^[IVX]+\s+`.
2. Replace `\s*[:;]\s+` with ` - `. The `;` covers a Discogs typo in No. 79/4, `Finale; Vivace`.
3. Remove trailing spaces and dashes: No. 60/5 `Adagio (Di Lamentatione) -`.
4. Keep everything else, including Discogs capitals, brackets (`[Allegro]`) and accents (`Più Tosto`).

### Functions
```python
@dataclass(frozen=True)
class Movement:
    piece: PieceId               # symphony number or ExtraPiece
    number: int
    metadata: TrackMetadata      # models.py
    filename: str                # from generate_filename(metadata, EXTENSION)

parse_source_name(name: str) -> tuple[PieceId, int, str | None] | None   # piece, movement, nickname
clean_title(raw: str) -> str
piece_name(heading: str, file_nickname: str | None) -> str           # ValueError if unresolved
build_movements(release, nicknames: dict[PieceId, str | None]) -> list[Movement]
check(box: Path, movements) -> tuple[list[tuple[Path, Path, Movement]], list[str]]   # pending, problems
apply(pending, handler: ID3Handler) -> None                          # raises on first failure
run(music_root, client, handler, folder_manager, dry_run=False, yes=False) -> int   # the flow below; tests inject a fake client
main(argv: list[str] | None = None) -> int   # parses options, builds the clients, calls run
```
On a rerun, a finished piece has no source filename to take a nickname from. Take it from the existing piece folder name instead: `^Symphony No\. (?P<n>\d{3}) in [^']+?(?: '(?P<nick>.+)')?$`.

`run` collects the nicknames before calling `build_movements`. Two different nicknames for one symphony (compared as in step 5, ignoring case, accents and punctuation, so a half-moved `L'Impériale` folder and its remaining `L'Imperiale` files agree), or a symphony with neither files nor a folder, is reported as a problem rather than raising `ValueError`. In that case report the problems and exit 1 without building movements.

### Flow
```
box = the one of SOURCE_FOLDER / TARGET_FOLDER that exists
      both or neither -> error
      TARGET_FOLDER   -> still check; all 414 present = "nothing to do"; anything else = error
release = client.get_master(MASTER_ID); None -> error
pending, problems = check(box, build_movements(...)); problems -> print all, exit 1
print plan: each piece folder, then old name -> new name
dry run -> exit 0; otherwise confirm unless --yes
for src, dst, mv in pending:
    handler.write_tags(str(src), mv.metadata, preserve_existing=False)   # False or exception -> stop
    dst.parent.mkdir(exist_ok=True); dst.exists() -> stop; src.rename(dst)
FolderManager().rename_folder(str(box), TARGET_FOLDER); .success False -> error
```

### Traps in the reused code
- `write_tags` defaults to `preserve_existing=True`, which lets old tag values win. Always pass `False`.
- `write_tags` fails in two ways: it returns `False` or raises `RuntimeError`. Handle both.
- `DiscogsClient.get_master` returns `None` on any network error and does not retry.
- `FolderManager` cannot move and rename a file into another folder, so use `Path.rename` for files.
- `rename_folder` reports failure if the name is already right, so skip it when `box` is already `TARGET_FOLDER`.
- Ignore dotfiles (`.DS_Store`). Any other unexpected file or folder in the box is a problem.
- The disk ignores case in names. Targets are always in new subfolders, so case-only renames can't collide.

## Checks
- Add `tests/test_haydn_symphonies_tagger.py`: both filename styles, piece names, numbering, missing movement, existing target, dry run, rerun.
- Run the full test suite, then a dry run on the real folder for you to review. The real run waits for your go-ahead.

### Test cases
Use `tmp_path`, `make_mp3` from `tests/test_id3_handler_extra.py`, and a fake client whose `get_master` returns a small hand-built `DiscogsRelease`. No network.
- Filenames: style A with and without a nickname, leading space in the nickname, `L'Imperiale`, a title containing ` - `, style B, and an unparseable name.
- Piece names: flat, sharp, `No.103` without a space, two nicknames, no matching nickname.
- Titles: each rule above, plus `I Vivace` (only the numeral goes).
- Numbering: a piece starting at position `1-4` is numbered 1/3 to 3/3; extra pieces are included; an unknown heading stops the run.
- Checks: missing movement, duplicate, unexpected file, source and target both present. Each exits 1 with no file changed.
- Dry run: names and file contents are unchanged.
- Real run: tags are right, `TCOM` survives, and the top folder is renamed.
- Failure: `write_tags` returns `False` or raises on the second file. The run stops, the top folder keeps its name, and a rerun finishes. Use a symphony with an accented nickname (`L'Impériale`).
- Rerun after success: exits 0 and changes nothing. `get_master` returning `None` exits 1.

### Commands
```sh
python -m pytest -q
python one_off/haydn_symphonies_tagger.py --music-root "/Volumes/data_2/onedrive/Music/Haydn, Joseph" --dry-run
```

## Order of work
1. **In parallel**, against the signatures above: (a) the script, (b) the test file.
2. Then, in sequence: full test suite, real dry run, your review, real run, a second run that should report nothing to do, OneDrive sync.

## Notes
- The script does not touch OneDrive. Sync `Haydn, Joseph` afterwards; rclone will remove the old remote names.
- Sync with `main.py "<Haydn, Joseph>" --sync-only --onedrive-root <your usual root>`, with `--dry-run` first. Every file's tags change, so expect to upload about 2 GB.
- There is no undo in the script. Before the real run, either copy the folder (2 GB; 437 GB is free) or confirm the remote copy is complete. Don't run any OneDrive sync until you have checked the result.
- Running `main.py` on these folders later would offer to rename them to `1991 - Symphony No. …`. `--no-rename` avoids that.
- `flows.md` needs no update, because the script doesn't change the main processing flow.
