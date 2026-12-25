"""ForgePOS visual theme: palette, fonts and ttk styles.

Colours and type choices follow ``docs/DESIGN.md`` — a traditional, compact
Windows business-software look with high contrast and clear hierarchy.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

COLORS: dict[str, str] = {
    "bg": "#E9EDF2",
    "workspace": "#FFFFFF",
    "soft": "#F6F8FA",
    "sidebar": "#263746",
    "sidebar_hover": "#31506A",
    "sidebar_text": "#D7E0E8",
    "sidebar_muted": "#8FA5B6",
    "sidebar_selected": "#DCEAF5",
    "sidebar_selected_text": "#1B2A38",
    "primary": "#176B45",
    "primary_hover": "#125637",
    "primary_disabled": "#8FB7A2",
    "secondary": "#315B78",
    "secondary_hover": "#26495F",
    "border": "#B8C2CC",
    "border_soft": "#D9E0E7",
    "text": "#202830",
    "muted": "#5D6872",
    "error": "#B43B35",
    "success": "#176B45",
    "success_bg": "#E4F2EA",
    "available_bg": "#DDEFE3",
    "occupied_bg": "#F8E4D7",
    "occupied_text": "#8A4B1F",
    "white": "#FFFFFF",
}

FONT_FAMILY = "Segoe UI"


def ui_font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    """Return a Tk font tuple using the ForgePOS type family."""
    return (FONT_FAMILY, size, weight)


def apply_theme(root: tk.Misc) -> ttk.Style:
    """Configure the shared ttk styles once for the whole application."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass  # keep the platform default if clam is unavailable

    root.configure(bg=COLORS["bg"])
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=FONT_FAMILY, size=10)
        except tk.TclError:
            pass

    # ---- containers -------------------------------------------------------
    style.configure(".", background=COLORS["bg"], foreground=COLORS["text"], font=ui_font(10))
    style.configure("App.TFrame", background=COLORS["bg"])
    style.configure("White.TFrame", background=COLORS["workspace"])
    style.configure("Form.TFrame", background=COLORS["workspace"])
    style.configure(
        "Card.TFrame",
        background=COLORS["workspace"],
        relief="solid",
        borderwidth=1,
        bordercolor=COLORS["border_soft"],
        lightcolor=COLORS["border_soft"],
        darkcolor=COLORS["border_soft"],
    )
    style.configure(
        "SoftCard.TFrame",
        background=COLORS["soft"],
        relief="solid",
        borderwidth=1,
        bordercolor=COLORS["border_soft"],
        lightcolor=COLORS["border_soft"],
        darkcolor=COLORS["border_soft"],
    )
    style.configure("Notice.TFrame", background=COLORS["success_bg"])
    style.configure("TSeparator", background=COLORS["border_soft"])

    # ---- labels -----------------------------------------------------------
    style.configure("PageTitle.TLabel", background=COLORS["bg"], foreground=COLORS["text"], font=ui_font(19, "bold"))
    style.configure("PageSub.TLabel", background=COLORS["bg"], foreground=COLORS["muted"], font=ui_font(10))
    style.configure("CardTitle.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(13, "bold"))
    style.configure("CardText.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(10))
    style.configure("CardStrong.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("TileTitle.TLabel", background=COLORS["soft"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("TileText.TLabel", background=COLORS["soft"], foreground=COLORS["muted"], font=ui_font(9))

    # ---- login form -------------------------------------------------------
    style.configure("FormTitle.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(20, "bold"))
    style.configure("FormSub.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(10))
    style.configure("Field.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("Hint.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("Error.TLabel", background=COLORS["workspace"], foreground=COLORS["error"], font=ui_font(10))
    style.configure("WhiteMuted.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("NoticeText.TLabel", background=COLORS["success_bg"], foreground=COLORS["success"], font=ui_font(9))

    style.configure(
        "Login.TEntry",
        fieldbackground=COLORS["white"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        insertcolor=COLORS["text"],
        padding=(10, 8),
        relief="solid",
        borderwidth=1,
        font=ui_font(11),
    )
    style.map(
        "Login.TEntry",
        bordercolor=[("focus", COLORS["secondary"])],
        lightcolor=[("focus", COLORS["secondary"])],
        darkcolor=[("focus", COLORS["secondary"])],
    )
    style.configure(
        "Login.TCheckbutton",
        background=COLORS["workspace"],
        foreground=COLORS["muted"],
        font=ui_font(9),
        focuscolor=COLORS["workspace"],
    )
    style.map(
        "Login.TCheckbutton",
        background=[("active", COLORS["workspace"])],
        foreground=[("active", COLORS["text"])],
    )

    # ---- buttons ----------------------------------------------------------
    style.configure(
        "Primary.TButton",
        background=COLORS["primary"],
        foreground=COLORS["white"],
        font=ui_font(10, "bold"),
        padding=(18, 10),
        borderwidth=0,
        relief="flat",
        focuscolor=COLORS["primary"],
    )
    style.map(
        "Primary.TButton",
        background=[
            ("disabled", COLORS["primary_disabled"]),
            ("pressed", COLORS["primary_hover"]),
            ("active", COLORS["primary_hover"]),
        ],
        foreground=[("disabled", "#EAF2ED")],
    )
    style.configure(
        "HeaderButton.TButton",
        background=COLORS["secondary"],
        foreground=COLORS["white"],
        font=ui_font(9, "bold"),
        padding=(14, 7),
        borderwidth=0,
        relief="flat",
        focuscolor=COLORS["secondary"],
    )
    style.map(
        "HeaderButton.TButton",
        background=[("pressed", COLORS["secondary_hover"]), ("active", COLORS["secondary_hover"])],
    )
    style.configure(
        "Ghost.TButton",
        background=COLORS["workspace"],
        foreground=COLORS["secondary"],
        font=ui_font(10, "bold"),
        padding=(14, 8),
        borderwidth=1,
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        relief="solid",
        focuscolor=COLORS["workspace"],
    )
    style.map(
        "Ghost.TButton",
        background=[("active", "#F1F5F8"), ("pressed", "#E6EDF2")],
        bordercolor=[("active", COLORS["secondary"])],
    )

    style.configure("TCombobox", fieldbackground=COLORS["white"], background=COLORS["white"], foreground=COLORS["text"])
    return style
