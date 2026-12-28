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
    "header_hover": "#F1F5F8",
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
    "secondary_disabled": "#8EA3B4",
    "border": "#B8C2CC",
    "border_soft": "#D9E0E7",
    "text": "#202830",
    "muted": "#5D6872",
    "error": "#B43B35",
    "error_bg": "#FBEAE9",
    "success": "#176B45",
    "success_bg": "#E4F2EA",
    "available_bg": "#DDEFE3",
    "occupied_bg": "#F8E4D7",
    "occupied_text": "#8A4B1F",
    "white": "#FFFFFF",
    "stripe": "#F7F9FB",
    "disabled_bg": "#EEF1F4",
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
    style.configure("Header.TFrame", background=COLORS["workspace"])
    style.configure("Nav.TFrame", background=COLORS["sidebar"])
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
    style.configure("CardTitle.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(12, "bold"))
    style.configure("CardText.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(10))
    style.configure("CardStrong.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("TileTitle.TLabel", background=COLORS["soft"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("TileText.TLabel", background=COLORS["soft"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("Stat.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(17, "bold"))
    style.configure("StatMuted.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("StatSmall.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("SoftStat.TLabel", background=COLORS["soft"], foreground=COLORS["text"], font=ui_font(13, "bold"))
    style.configure("SoftMuted.TLabel", background=COLORS["soft"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("SoftTitle.TLabel", background=COLORS["soft"], foreground=COLORS["text"], font=ui_font(10, "bold"))

    # ---- login / dialog forms ----------------------------------------------
    style.configure("FormTitle.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(20, "bold"))
    style.configure("FormSub.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(10))
    style.configure("DialogTitle.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(14, "bold"))
    style.configure("Field.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(10, "bold"))
    style.configure("FieldInline.TLabel", background=COLORS["workspace"], foreground=COLORS["text"], font=ui_font(10))
    style.configure("Hint.TLabel", background=COLORS["workspace"], foreground=COLORS["muted"], font=ui_font(9))
    style.configure("Error.TLabel", background=COLORS["workspace"], foreground=COLORS["error"], font=ui_font(10))
    style.configure("SmallError.TLabel", background=COLORS["workspace"], foreground=COLORS["error"], font=ui_font(9))
    style.configure("SmallOk.TLabel", background=COLORS["workspace"], foreground=COLORS["success"], font=ui_font(9, "bold"))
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
    style.configure(
        "Form.TEntry",
        fieldbackground=COLORS["white"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        insertcolor=COLORS["text"],
        padding=(7, 5),
        relief="solid",
        borderwidth=1,
        font=ui_font(10),
    )
    style.configure("Form.TCombobox", padding=(6, 4), arrowsize=14)
    for entry_style in ("Login.TEntry", "Form.TEntry"):
        style.map(
            entry_style,
            bordercolor=[("focus", COLORS["secondary"])],
            lightcolor=[("focus", COLORS["secondary"])],
            darkcolor=[("focus", COLORS["secondary"])],
            fieldbackground=[("disabled", COLORS["soft"])],
            foreground=[("disabled", COLORS["muted"])],
        )
    style.map(
        "Form.TCombobox",
        fieldbackground=[("readonly", COLORS["white"]), ("disabled", COLORS["soft"])],
        foreground=[("readonly", COLORS["text"]), ("disabled", COLORS["muted"])],
        selectbackground=[("readonly", COLORS["white"])],
        selectforeground=[("readonly", COLORS["text"])],
        bordercolor=[("focus", COLORS["secondary"])],
    )
    style.configure(
        "Login.TCheckbutton",
        background=COLORS["workspace"],
        foreground=COLORS["muted"],
        font=ui_font(9),
        focuscolor=COLORS["workspace"],
    )
    style.configure(
        "Form.TCheckbutton",
        background=COLORS["workspace"],
        foreground=COLORS["text"],
        font=ui_font(10),
        focuscolor=COLORS["workspace"],
    )
    for check_style in ("Login.TCheckbutton", "Form.TCheckbutton"):
        style.map(
            check_style,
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
        "DineIn.TButton",
        background=COLORS["secondary"],
        foreground=COLORS["white"],
        font=ui_font(12, "bold"),
        padding=(26, 14),
        borderwidth=0,
        relief="flat",
        focuscolor=COLORS["secondary"],
    )
    style.map(
        "DineIn.TButton",
        background=[
            ("disabled", COLORS["secondary_disabled"]),
            ("pressed", COLORS["secondary_hover"]),
            ("active", COLORS["secondary_hover"]),
        ],
        foreground=[("disabled", "#EDF2F6")],
    )
    style.configure(
        "SmallPrimary.TButton",
        background=COLORS["primary"],
        foreground=COLORS["white"],
        font=ui_font(9, "bold"),
        padding=(12, 6),
        borderwidth=0,
        relief="flat",
        focuscolor=COLORS["primary"],
    )
    style.map(
        "SmallPrimary.TButton",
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
        padding=(14, 6),
        borderwidth=0,
        relief="flat",
        focuscolor=COLORS["secondary"],
    )
    style.map(
        "HeaderButton.TButton",
        background=[("pressed", COLORS["secondary_hover"]), ("active", COLORS["secondary_hover"])],
    )
    for name, font_size, pad in (("Ghost.TButton", 10, (14, 8)), ("SmallGhost.TButton", 9, (10, 5))):
        style.configure(
            name,
            background=COLORS["workspace"],
            foreground=COLORS["secondary"],
            font=ui_font(font_size, "bold"),
            padding=pad,
            borderwidth=1,
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            relief="solid",
            focuscolor=COLORS["workspace"],
        )
        style.map(
            name,
            background=[("disabled", COLORS["soft"]), ("active", COLORS["header_hover"]), ("pressed", "#E6EDF2")],
            foreground=[("disabled", COLORS["muted"])],
            bordercolor=[("active", COLORS["secondary"])],
        )
    for name, font_size, pad in (("Danger.TButton", 10, (14, 8)), ("SmallDanger.TButton", 9, (10, 5))):
        style.configure(
            name,
            background=COLORS["workspace"],
            foreground=COLORS["error"],
            font=ui_font(font_size, "bold"),
            padding=pad,
            borderwidth=1,
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            relief="solid",
            focuscolor=COLORS["workspace"],
        )
        style.map(
            name,
            background=[("disabled", COLORS["soft"]), ("active", COLORS["error_bg"]), ("pressed", "#F3DAD7")],
            foreground=[("disabled", COLORS["muted"])],
            bordercolor=[("active", COLORS["error"])],
        )

    # ---- tables -----------------------------------------------------------
    style.configure(
        "Treeview",
        background=COLORS["workspace"],
        fieldbackground=COLORS["workspace"],
        foreground=COLORS["text"],
        rowheight=24,
        font=ui_font(10),
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        borderwidth=1,
        relief="solid",
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["sidebar_selected"])],
        foreground=[("selected", COLORS["sidebar_selected_text"])],
    )
    style.configure(
        "Treeview.Heading",
        background="#EDF1F5",
        foreground=COLORS["text"],
        font=ui_font(9, "bold"),
        padding=(6, 5),
        relief="flat",
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", "#E2E9F0")],
    )
    style.configure(
        "Vertical.TScrollbar",
        background="#D5DDE4",
        troughcolor=COLORS["soft"],
        bordercolor=COLORS["soft"],
        arrowcolor=COLORS["muted"],
        lightcolor="#D5DDE4",
        darkcolor="#D5DDE4",
    )
    style.configure("TCombobox", fieldbackground=COLORS["white"], background=COLORS["white"], foreground=COLORS["text"])
    return style
