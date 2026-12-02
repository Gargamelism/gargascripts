"""Readline-backed line editing for interactive prompts."""

import re
import readline

_BINDINGS = [
    r'"\e[1;3D": backward-word',  # Option+← (xterm/tmux)
    r'"\e[1;3C": forward-word',  # Option+→
    r'"\eb": backward-word',  # Option+← (Meta / iTerm2 natural editing)
    r'"\ef": forward-word',  # Option+→
    r'"\e[1;9D": beginning-of-line',  # Cmd+←
    r'"\e[1;9C": end-of-line',  # Cmd+→
    r'"\e[H": beginning-of-line',  # Home
    r'"\e[F": end-of-line',  # End
    r'"\C-u": unix-line-discard',  # Cmd+Backspace
    r'"\C-k": kill-line',  # Cmd+Del
    r'"\e[3;9~": kill-line',  # Cmd+Del (modified Delete)
    r'"\e[3~": delete-char',  # Del
    r'"\e\177": backward-kill-word',  # Option+Backspace
    r'"\e\C-h": backward-kill-word',  # Option+Backspace (^H terminals)
    r'"\ed": kill-word',  # Option+Del
    r'"\e[3;3~": kill-word',  # Option+Del (modified Delete)
]

_ANSI_RE = re.compile(r"(\x1b\[[0-9;]*m)")


def enable_line_editing() -> None:
    """Activate readline for input() and add macOS-style key bindings."""
    for binding in _BINDINGS:
        readline.parse_and_bind(binding)


def read_line(prompt: str = "") -> str:
    """input() with ANSI codes marked invisible so readline tracks the cursor."""
    return input(_ANSI_RE.sub("\001\\1\002", prompt))
