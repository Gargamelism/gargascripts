"""Editing dialogs for InteractivePrompts."""

import dataclasses
from enum import StrEnum
from typing import List

from .line_input import read_line
from models import AudioFile, CollisionMap, EditBase

CANCEL_KEY = "c"
DONE_KEY = "x"


class SkippedMenuKey(StrEnum):
    """Keys of the skipped-files menu, in the order the prompt lists them."""

    ALBUM = "a"
    DONE = "d"


def handle_edit_track(ui, audio_files: List[AudioFile]) -> None:
    editable_files = [af for af in audio_files if af.proposed_tags]
    if not editable_files:
        print(ui._c("yellow", "No files with proposed tags to edit."))
        return

    print(f"\n{ui._c('cyan', 'Select track to edit:')}")
    for i, af in enumerate(editable_files, 1):
        filename = af.display_name
        title = af.proposed_tags.title if af.proposed_tags else "(no proposed tags)"
        print(f"  [{i}] {filename}")
        print(f"      Proposed title: {title}")
    print(f"  [{CANCEL_KEY}] Cancel")

    while True:
        choice = (
            read_line(f"\n{ui._c('bold', f'Select track [1-{len(editable_files)}/{CANCEL_KEY}]: ')} ")
            .strip()
            .lower()
        )
        if choice == CANCEL_KEY:
            return
        try:
            idx = int(choice)
            if 1 <= idx <= len(editable_files):
                ui._edit_track_fields(editable_files[idx - 1])
                return
        except ValueError:
            pass
        print(ui._c("red", "Invalid selection. Try again."))


def edit_collision_files(ui, collisions: CollisionMap) -> None:
    files: List[AudioFile] = list({af for files in collisions.values() for af in files})

    print(f"\n{ui._c('cyan', 'Select a file to edit:')}")
    for i, af in enumerate(files, 1):
        tags = af.proposed_tags or af.current_tags
        print(
            f"  [{i}] {af.display_name}  ->  track {tags.track_number}, {tags.title}"
        )
    print(f"  [{CANCEL_KEY}] Cancel (back to collision menu)")

    while True:
        choice = (
            read_line(f"\n{ui._c('bold', f'Select file [1-{len(files)}/{CANCEL_KEY}]: ')} ")
            .strip()
            .lower()
        )
        if choice == CANCEL_KEY:
            return
        try:
            idx = int(choice)
            if 1 <= idx <= len(files):
                af = files[idx - 1]
                if af.proposed_tags is None:
                    af.proposed_tags = dataclasses.replace(af.current_tags)
                ui._edit_track_fields(af)
                return
        except ValueError:
            pass
        print(ui._c("red", "Invalid selection. Try again."))


def handle_edit_album(ui, audio_files: List[AudioFile]) -> None:
    editable_files = [af for af in audio_files if af.proposed_tags]
    if not editable_files:
        print(ui._c("yellow", "No files with proposed tags to edit."))
        return

    fields = {
        "a": ("Artist", "artist", False),
        "b": ("Album", "album", False),
        "l": ("Album Artist", "album_artist", False),
        "y": ("Year", "year", True),
        "g": ("Genre", "genre", False),
        "N": ("Total Tracks", "total_tracks", True),
        "d": ("Disc Number", "disc_number", True),
        "D": ("Total Discs", "total_discs", True),
    }

    ref = editable_files[0].proposed_tags

    while True:
        print(f"\n{ui._c('cyan', 'Album edit — changes apply to all tracks:')}")
        for key, (display_name, attr_name, _) in fields.items():
            value = getattr(ref, attr_name)
            value_str = str(value) if value is not None else ui._c("dim", "(empty)")
            print(f"  [{key}] {display_name}: {value_str}")
        print(f"  [{DONE_KEY}] Done")

        choice = read_line(f"\n{ui._c('bold', 'Select field to edit: ')} ").strip()
        if choice == DONE_KEY:
            return
        if choice not in fields:
            print(ui._c("red", "Invalid selection. Try again."))
            continue

        display_name, attr_name, is_int = fields[choice]
        current_value = getattr(ref, attr_name)
        default_str = f" [{current_value}]" if current_value is not None else ""
        new_value = read_line(f"  {display_name}{default_str}: ").strip()

        if not new_value and current_value is not None:
            continue

        if not new_value:
            parsed = None
        elif is_int:
            try:
                parsed = int(new_value)
            except ValueError:
                print(ui._c("red", "Invalid number. Value not changed."))
                continue
        else:
            parsed = new_value

        for af in editable_files:
            setattr(af.proposed_tags, attr_name, parsed)
        print(
            ui._c(
                "green", f"  {display_name} updated on {len(editable_files)} track(s)."
            )
        )


def review_skipped_files(ui, skipped_files: List[AudioFile]) -> None:
    keys = "/".join(SkippedMenuKey)
    while True:
        print(
            f"\n{ui._c('cyan', f'Skipped files ({len(skipped_files)}) — select to edit:')}"
        )
        for i, af in enumerate(skipped_files, 1):
            filename = af.display_name
            tags = af.proposed_tags or af.current_tags
            title = tags.title or ui._c("dim", "(no title)")
            artist = tags.artist or ui._c("dim", "(no artist)")
            print(f"  [{i}] {filename}  —  {artist} / {title}")
        print(f"  [{SkippedMenuKey.ALBUM}] Edit album (apply a field to all files)")
        print(f"  [{SkippedMenuKey.DONE}] Done")

        choice = (
            read_line(f"\n{ui._c('bold', f'Select file [1-{len(skipped_files)}/{keys}]: ')} ")
            .strip()
            .lower()
        )
        match choice:
            case SkippedMenuKey.DONE:
                return
            case SkippedMenuKey.ALBUM:
                for af in skipped_files:
                    if af.proposed_tags is None:
                        af.proposed_tags = dataclasses.replace(af.current_tags)
                ui._handle_edit_album(skipped_files)
                continue
        try:
            idx = int(choice)
            if 1 <= idx <= len(skipped_files):
                af = skipped_files[idx - 1]
                if af.proposed_tags is None:
                    af.proposed_tags = dataclasses.replace(af.current_tags)
                ui._edit_track_fields(af)
                continue
        except ValueError:
            pass
        print(ui._c("red", "Invalid selection. Try again."))


def edit_track_fields(ui, audio_file: AudioFile) -> None:
    if not audio_file.proposed_tags:
        print(ui._c("yellow", "This file has no proposed tags to edit."))
        return

    proposed = audio_file.proposed_tags
    current = audio_file.current_tags
    filename = audio_file.display_name

    conflicts = current.conflicts_with(proposed)
    if conflicts:
        print(
            f"\n{ui._c('yellow', f'{filename} has {len(conflicts)} field(s) where identification disagrees with existing tags:')}"
        )
        for name in conflicts:
            print(
                f"    {name}: existing={getattr(current, name)!r}  identified={getattr(proposed, name)!r}"
            )
        base = ui._prompt_choice(
            "Edit based on [i]dentification / [e]xisting tags:",
            {
                "i": EditBase.IDENTIFICATION,
                "identification": EditBase.IDENTIFICATION,
                "e": EditBase.EXISTING,
                "existing": EditBase.EXISTING,
            },
            default=EditBase.IDENTIFICATION,
        )
        if base == EditBase.EXISTING:
            for f in dataclasses.fields(proposed):
                setattr(proposed, f.name, getattr(current, f.name))

    fields = {
        "t": ("Title", "title", False),
        "a": ("Artist", "artist", False),
        "b": ("Album", "album", False),
        "l": ("Album Artist", "album_artist", False),
        "n": ("Track Number", "track_number", True),
        "N": ("Total Tracks", "total_tracks", True),
        "d": ("Disc Number", "disc_number", True),
        "D": ("Total Discs", "total_discs", True),
        "y": ("Year", "year", True),
        "g": ("Genre", "genre", False),
    }

    while True:
        print(f"\n{ui._c('bold', 'Editing:')} {filename}")
        print(f"\n{ui._c('cyan', 'Current proposed values:')}")
        for key, (display_name, attr_name, _) in fields.items():
            value = getattr(proposed, attr_name)
            value_str = str(value) if value is not None else ui._c("dim", "(empty)")
            print(f"  [{key}] {display_name}: {value_str}")
        print(f"  [{DONE_KEY}] Done editing this track")

        choice = read_line(f"\n{ui._c('bold', 'Select field to edit: ')} ").strip()
        if choice == DONE_KEY:
            return
        if choice not in fields:
            print(ui._c("red", "Invalid selection. Try again."))
            continue

        display_name, attr_name, is_int = fields[choice]
        current_value = getattr(proposed, attr_name)
        default_str = f" [{current_value}]" if current_value is not None else ""
        new_value = read_line(f"  {display_name}{default_str}: ").strip()

        if not new_value and current_value is not None:
            continue
        if not new_value:
            setattr(proposed, attr_name, None)
        elif is_int:
            try:
                setattr(proposed, attr_name, int(new_value))
            except ValueError:
                print(ui._c("red", "Invalid number. Value not changed."))
                continue
        else:
            setattr(proposed, attr_name, new_value)
        print(ui._c("green", f"  {display_name} updated."))
