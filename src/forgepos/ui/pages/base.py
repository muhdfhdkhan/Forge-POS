"""Base class shared by the ForgePOS workspace pages."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from forgepos.core.money import format_money


class BasePage(ttk.Frame):
    """A workspace page with access to the shell, services and signed-in user."""

    def __init__(self, parent: tk.Misc, shell, **kwargs: object) -> None:
        super().__init__(parent, style="App.TFrame")
        self.shell = shell
        self.services = shell.services
        self.user = shell.user
        self.symbol = self.services.settings.get("currency_symbol") or "Rs."
        self.build(**kwargs)

    def build(self, **kwargs: object) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    # ----------------------------------------------------------------- helpers
    def money(self, paisa: int) -> str:
        return format_money(paisa, self.symbol)

    def show_error(self, error: object) -> None:
        messagebox.showerror("ForgePOS", str(error), parent=self)

    def heading(self, title: str, subtitle: str = "") -> ttk.Frame:
        """Build the standard page heading and return its frame."""
        frame = ttk.Frame(self, style="App.TFrame")
        ttk.Label(frame, text=title, style="PageTitle.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(frame, text=subtitle, style="PageSub.TLabel").pack(anchor="w", pady=(1, 0))
        return frame

    def card(self, parent: tk.Misc, *, padding: tuple[int, int] = (14, 10), soft: bool = False) -> ttk.Frame:
        return ttk.Frame(parent, style="SoftCard.TFrame" if soft else "Card.TFrame", padding=padding)

    @staticmethod
    def make_tree(
        parent: tk.Misc,
        columns: tuple[str, ...],
        headings: dict[str, str],
        widths: dict[str, int],
        *,
        anchors: dict[str, str] | None = None,
        stretch: dict[str, bool] | None = None,
        height: int = 8,
        show: str = "headings",
        selectmode: str = "browse",
    ) -> tuple[ttk.Frame, ttk.Treeview]:
        """Create a Treeview with a vertical scrollbar inside its own frame."""
        wrap = ttk.Frame(parent, style="White.TFrame")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        tree = ttk.Treeview(wrap, columns=columns, show=show, height=height, selectmode=selectmode)
        for name in columns:
            tree.heading(name, text=headings.get(name, name), anchor="w")
            tree.column(
                name,
                width=widths.get(name, 90),
                minwidth=widths.get(name, 90) // 2,
                anchor=(anchors or {}).get(name, "w"),
                stretch=(stretch or {}).get(name, False),
            )
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        tree.tag_configure("odd", background="#F7F9FB")
        return wrap, tree
