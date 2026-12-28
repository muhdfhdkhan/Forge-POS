"""Base modal dialogs and small form helpers shared by ForgePOS screens."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import ttk
from typing import Callable

from forgepos import APP_NAME
from forgepos.core.errors import ForgeError
from forgepos.core.money import rupees_to_paisa
from forgepos.modules.auth import AuthError
from forgepos.ui.theme import COLORS, ui_font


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


def form_field(
    parent: ttk.Frame,
    row: int,
    label: str,
    variable: tk.StringVar,
    *,
    column: int = 0,
    show: str | None = None,
    hint: str | None = None,
    width: int | None = None,
) -> ttk.Entry:
    """Add a labelled entry (label above input) to a grid form; return the entry."""
    ttk.Label(parent, text=label, style="Field.TLabel").grid(
        row=row, column=column, sticky="w", padx=(0, 12), pady=(0, 3)
    )
    entry = ttk.Entry(parent, textvariable=variable, style="Form.TEntry", font=ui_font(10))
    if width:
        entry.configure(width=width)
    if show:
        entry.configure(show=show)
    entry.grid(row=row + 1, column=column, sticky="ew", padx=(0, 12), pady=(0, 6))
    if hint:
        ttk.Label(
            parent, text=hint, style="Hint.TLabel", wraplength=380, justify="left"
        ).grid(row=row + 2, column=column, sticky="w", padx=(0, 12), pady=(0, 6))
    return entry


class ModalDialog(tk.Toplevel):
    """A centred modal dialog with a title, content area, error line and Save/Cancel.

    Subclasses implement ``build(content)`` and ``on_save()``. Business errors
    raised by ``on_save`` are shown inline and the dialog stays open so the user
    can correct the input. ``show()`` blocks until the dialog closes and returns
    the value produced by ``on_save`` (or ``None`` when cancelled).
    """

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        *,
        width: int = 480,
        save_text: str = "Save",
        on_save: Callable[[], object] | None = None,
        subtitle: str | None = None,
        cancel_text: str | None = "Cancel",
        show_save: bool = True,
    ) -> None:
        super().__init__(parent)
        self.withdraw()
        self.title(f"{APP_NAME} — {title}")
        self.configure(bg=COLORS["workspace"])
        self.resizable(False, False)
        self._top = parent.winfo_toplevel()
        self.transient(self._top)
        self.result: object = None
        self._on_save = on_save
        self._width = width
        self._first_focus: tk.Misc | None = None

        outer = tk.Frame(
            self, bg=COLORS["workspace"], highlightbackground=COLORS["border"], highlightthickness=1
        )
        outer.pack(fill="both", expand=True)
        panel = ttk.Frame(outer, style="Form.TFrame", padding=(20, 16))
        panel.pack(fill="both", expand=True)

        ttk.Label(panel, text=title, style="DialogTitle.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(
                panel,
                text=subtitle,
                style="CardText.TLabel",
                wraplength=width - 40,
                justify="left",
            ).pack(anchor="w", pady=(2, 6))

        self._content = ttk.Frame(panel, style="Form.TFrame")
        self._content.pack(fill="both", expand=True, pady=(8, 0))
        self.build(self._content)

        self._error_label = ttk.Label(
            panel, text="", style="Error.TLabel", wraplength=width - 40, justify="left"
        )
        self._error_label.pack(anchor="w", fill="x", pady=(6, 0))

        footer = ttk.Frame(panel, style="Form.TFrame")
        footer.pack(fill="x", pady=(10, 0))
        self._footer = footer
        self.cancel_button: ttk.Button | None = None
        if cancel_text is not None:
            self.cancel_button = ttk.Button(
                footer, text=cancel_text, style="Ghost.TButton", command=self.cancel, cursor="hand2"
            )
            self.cancel_button.pack(side="right")
        self.save_button: ttk.Button | None = None
        if show_save:
            self.save_button = ttk.Button(
                footer, text=save_text, style="Primary.TButton", command=self.submit, cursor="hand2"
            )
            self.save_button.pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _event: self.cancel())
        self.protocol("WM_DELETE_WINDOW", self.cancel)

        self.update_idletasks()
        width_px = self.winfo_reqwidth()
        height_px = self.winfo_reqheight()
        if self._top.winfo_ismapped() and self._top.winfo_width() > 1:
            x = self._top.winfo_rootx() + max(0, (self._top.winfo_width() - width_px) // 2)
            y = self._top.winfo_rooty() + max(0, (self._top.winfo_height() - height_px) // 3)
        else:
            x = max(0, (self.winfo_screenwidth() - width_px) // 2)
            y = max(0, (self.winfo_screenheight() - height_px) // 3)
        self.geometry(f"{width_px}x{height_px}+{x}+{y}")

        self.deiconify()
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after(20, self._apply_focus)

    def _apply_focus(self) -> None:
        try:
            if not self.winfo_exists():
                return
            target = self._first_focus if self._first_focus is not None else self
            if target is not None and target.winfo_exists():
                target.focus_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ overridables
    def build(self, body: ttk.Frame) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def on_save(self) -> object:  # pragma: no cover - overridden
        return None

    # ----------------------------------------------------------------- helpers
    def focus_first(self, widget: tk.Misc) -> None:
        self._first_focus = widget

    def set_error(self, message: str) -> None:
        if self.winfo_exists() and hasattr(self, "_error_label"):
            self._error_label.configure(text=message)

    def submit(self) -> None:
        if not self.winfo_exists():
            return
        self._error_label.configure(text="")
        try:
            result = self.on_save()
        except (ForgeError, AuthError, ValueError, sqlite3.Error) as exc:
            self.set_error(str(exc) or "The value entered is not valid.")
            return
        self.result = result
        self.close()

    def cancel(self) -> None:
        self.result = None
        self.close()

    def close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        if self.winfo_exists():
            self.destroy()

    @classmethod
    def show(cls, parent: tk.Misc, **kwargs: object) -> object:
        """Create the dialog on ``parent``, wait for it and return its result."""
        dialog = cls(parent, **kwargs)  # type: ignore[arg-type]
        try:
            parent.wait_window(dialog)
        except tk.TclError:
            pass
        return dialog.result


class ReasonDialog(ModalDialog):
    """Ask for a short required reason (cancel, reopen, void, adjustments)."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        subtitle: str | None = None,
        label: str = "Reason",
        save_text: str = "Confirm",
        cancel_text: str | None = "Cancel",
        max_length: int = 200,
        required: bool = True,
    ) -> None:
        self._label = label
        self._max_length = max_length
        self._required = required
        self.reason_var = tk.StringVar()
        super().__init__(
            parent,
            title,
            width=480,
            save_text=save_text,
            cancel_text=cancel_text,
            subtitle=subtitle,
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=self._label, style="Field.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        entry = ttk.Entry(body, textvariable=self.reason_var, style="Form.TEntry")
        entry.grid(row=1, column=0, sticky="ew")
        entry.bind("<Return>", lambda _event: self.submit())
        self.focus_first(entry)

    def on_save(self) -> object:
        reason = " ".join(self.reason_var.get().split())
        if self._required and not reason:
            raise ForgeError("Enter a reason to continue.")
        if len(reason) > self._max_length:
            raise ForgeError(f"Keep the reason under {self._max_length} characters.")
        return reason
