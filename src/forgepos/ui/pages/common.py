"""Small shared helpers for screen pages."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from functools import partial
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import rupees_to_paisa
from forgepos.ui.theme import COLORS


class ScrollArea(tk.Frame):
    """A vertically scrollable area whose scrollbar only appears when needed.

    Put page content inside ``self.body``. The body is kept at the width of the
    visible area and can grow taller than the window; the mouse wheel scrolls
    it while the pointer is over the area.
    """

    def __init__(self, parent: tk.Misc, *, bg: str = COLORS["bg"]) -> None:
        super().__init__(parent, bg=bg)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(
            self, orient="vertical", command=self.canvas.yview, style="Vertical.TScrollbar"
        )
        self.body = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

    def _on_body_configure(self, _event: object = None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._sync_scrollbar()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        self._sync_scrollbar()

    def _sync_scrollbar(self) -> None:
        needs = self.body.winfo_reqheight() > self.canvas.winfo_height() + 1
        if needs and not self.scrollbar.winfo_manager():
            self.scrollbar.grid(row=0, column=1, sticky="ns")
        elif not needs and self.scrollbar.winfo_manager():
            self.scrollbar.grid_remove()
            self.canvas.yview_moveto(0)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not self.canvas.winfo_exists():
            return
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            widget = None
        inside = False
        current = widget
        while current is not None:
            if current is self.canvas:
                inside = True
                break
            current = getattr(current, "master", None)
        if not inside:
            return
        steps = int(-event.delta / 120) if event.delta else 0
        if steps:
            self.canvas.yview_scroll(steps, "units")

    def destroy(self) -> None:
        try:
            self.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        super().destroy()


def short_datetime(value: str | None) -> str:
    """Format ``YYYY-MM-DD HH:MM:SS`` as ``24 Dec 2026, 03:15 PM``."""
    if not value:
        return "—"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern).strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            continue
    return value


def short_time(value: str | None) -> str:
    """Format a timestamp as ``24 Dec, 03:15 PM`` (compact for tables)."""
    if not value:
        return "—"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern).strftime("%d %b, %I:%M %p")
        except ValueError:
            continue
    return value


def compact_datetime(value: str | None) -> str:
    """Format a timestamp as ``24 Dec, 15:15`` (24-hour, for narrow columns)."""
    if not value:
        return "—"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern).strftime("%d %b, %H:%M")
        except ValueError:
            continue
    return value


def autowrap(label: tk.Misc, minimum: int = 200) -> None:
    """Keep a wrapped label's wraplength equal to the width it is given.

    Pack or grid the label with ``fill="x"`` / ``sticky="ew"`` so its width
    follows its parent; the text then wraps cleanly at any window size.
    """
    label.bind("<Configure>", partial(_autowrap_event, label, minimum), add="+")


def _autowrap_event(widget: tk.Misc, minimum: int, event: tk.Event) -> None:
    width = max(minimum, event.width - 2)
    try:
        current = int(widget.cget("wraplength") or 0)
    except (TypeError, ValueError):
        current = 0
    if current != width:
        widget.configure(wraplength=width)


def parse_money(text: str, label: str) -> int:
    """Parse a rupee amount typed by the user into integer paisa."""
    cleaned = (text or "").strip().replace("Rs.", "").replace("rs.", "").replace("₨", "").strip()
    if not cleaned:
        raise ForgeError(f"Enter {label}.")
    try:
        return rupees_to_paisa(cleaned)
    except ValueError as exc:
        raise ForgeError(f"Enter a valid amount for {label}.") from exc


def parse_optional_money(text: str, label: str) -> int:
    """Parse an optional rupee amount; blank means zero."""
    if not (text or "").strip():
        return 0
    return parse_money(text, label)
