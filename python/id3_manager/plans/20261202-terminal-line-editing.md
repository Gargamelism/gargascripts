# Terminal-style line editing for interactive prompts

> Paths relative to `gargascripts/python/id3_manager/`. Verified 2026-12-02.

## Context
All prompts use bare `input()` (`interactive/__init__.py:53`, `interactive/display.py:109`,
`interactive/editing.py` ×7, `interactive/search.py` ×9). Python only enables line
editing for `input()` once the `readline` module is imported — it never is, so
arrows print `^[[D`, and there is no word/line jumping or history.

The `.venv` Python (3.12, python-build-standalone) ships **GNU readline**, so no new
dependency is needed.

**About Cmd+arrow:** the terminal app, not Python, turns Cmd+← / Cmd+→ into bytes.
Common mappings are `^A`/`^E` (iTerm2 "Natural Text Editing", Ghostty, WezTerm) or
Home/End sequences. Readline binds both by default, so Cmd+arrow works once
readline is active, as long as the terminal sends one of those. tmux passes them through.

## Changes

### 1. `interactive/line_input.py` (new, ~30 lines)
- `enable_line_editing()`: `import readline` and add the bindings readline lacks by default:
  - `"\e[1;3D": backward-word`, `"\e[1;3C": forward-word` (Option+←/→ as xterm/tmux send them)
  - `"\e[1;9D"`/`"\e[1;9C"` → beginning/end-of-line (Cmd+arrow on terminals that send modifier 9)
  - `"\e[H"`/`"\e[F"` → beginning/end-of-line (Home/End, defensive)
  - Cmd+Backspace → delete to start of line, Cmd+Del → delete to end of line:
    - `"\C-u": unix-line-discard` and `"\C-k": kill-line`. These are readline defaults; bind
      them explicitly anyway, because iTerm2/Ghostty/WezTerm send `^U` for Cmd+Backspace and `^K` for Cmd+Del.
    - `"\e[3;9~": kill-line` for terminals that send Cmd+Del as a modified Delete key.
    - Plain Delete (`"\e[3~": delete-char`) — make it explicit so forward-delete works everywhere.
    - Terminal.app sends nothing for Cmd+Backspace/Del by default. Map them in
      Settings → Profiles → Keyboard to `\025` / `\013`.
  - Alt/Option+←/→ → word left/right, Alt+Backspace → delete previous word, Alt+Del → delete next word:
    - `"\eb": backward-word`, `"\ef": forward-word`. iTerm2 "Natural Text Editing" sends these,
      and so does any terminal with Option set as Meta/Esc+.
    - `"\e[1;3D"`/`"\e[1;3C"` (above) for xterm-style modified arrows (tmux, Ghostty, WezTerm).
    - `"\e\x7f": backward-kill-word`, `"\e\C-h": backward-kill-word` (Alt+Backspace; the second is
      for terminals that send `^H` as Backspace).
    - `"\ed": kill-word`, `"\e[3;3~": kill-word` (Alt+Del; the second is the xterm modified-Delete form).
    - Terminal.app: enable Settings → Profiles → Keyboard → "Use Option as Meta key", so it sends
      the `\e`-prefixed forms.
  - Built-in defaults already cover: ←/→, ↑/↓ history, `^A`/`^E`, `^W`, `^R` search.
  - Wrap in `try/except ImportError` so a Python build without readline still works with plain input.
- `read_line(prompt: str) -> str`: wraps each ANSI escape in the prompt with `\001…\002`
  (`re.sub(r"(\x1b\[[0-9;]*m)", "\001\\1\002", prompt)`), then calls `input()`.
  **Required:** without this, readline counts color codes as visible characters, so the
  cursor drifts and redraws break when you edit or recall history on colored prompts
  (`ui._c('bold', …)`).

### 2. Call `enable_line_editing()` once in `main()` (`main.py:183`)
Do it before the processor starts, and only when stdin is a TTY (`sys.stdin.isatty()`).

### 3. Replace `input(` with `read_line(` in `interactive/`
18 call sites. They keep the same signature and `.strip()` chains. Tests patch
`builtins.input`, and `read_line` still calls `input()`, so tests stay unchanged.

## Out of scope (optional follow-ups)
- **Pre-filling defaults for in-place editing**: for `[default]` prompts
  (`search.py:94/101/192`, `editing.py:111/240`), use `readline.set_startup_hook` to
  insert the default so you edit it instead of retyping it. This changes behavior, so
  decide separately.
- Persistent history file (`~/.id3_manager_history`).
- `one_off/*.py` scripts: they could import `read_line`, but they are one-offs.

## Verification
1. `.venv/bin/pytest`: all tests pass, with no test changes.
2. Run the tool manually in tmux on a test folder and check: ←/→, Option+←/→,
   Cmd+←/→, Cmd/Option+Backspace, Cmd+Del (with the cursor mid-line, deletes to end), Alt+Del (deletes next word), Del, ↑ recalling the previous answer, and editing a long
   colored prompt without the cursor drifting.
3. `python main.py … < /dev/null` (non-TTY) doesn't crash.
