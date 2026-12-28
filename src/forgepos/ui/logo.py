"""Tk image helper for showing the restaurant logo in the UI."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path

from forgepos.core.branding import resolve_logo, stored_logo_path


def load_logo_photo(
    parent: tk.Misc,
    path: str | Path | None,
    max_width: int,
    max_height: int,
) -> object | None:
    """Return a Tk ``PhotoImage`` thumbnail of ``path`` or None on any failure.

    ``PhotoImage`` objects must be kept alive by the caller (store them on the
    widget/dialog) or Tk will show an empty image.
    """
    text = str(path or "").strip()
    if not text:
        return None
    candidate = Path(text)
    if not candidate.is_file():
        return None
    try:
        from PIL import Image, ImageTk
    except Exception:  # pragma: no cover - Pillow is a runtime dependency
        return None
    try:
        with Image.open(candidate) as source:
            source.load()
            image = source.convert("RGBA")
            image.thumbnail((max(1, max_width), max(1, max_height)), Image.Resampling.LANCZOS)
            background = Image.new("RGBA", image.size, (255, 255, 255, 255))
            background.alpha_composite(image)
            return ImageTk.PhotoImage(background.convert("RGB"), master=parent)
    except Exception:
        return None


def logo_from_settings(settings: dict[str, str] | str | None) -> Path | None:
    """Resolve the configured logo path from settings (or a raw path string)."""
    return resolve_logo(settings)


__all__ = ["load_logo_photo", "logo_from_settings", "stored_logo_path"]
