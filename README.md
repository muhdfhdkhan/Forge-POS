# ForgePOS

**Fast-food restaurant POS & management system for Windows** — built by National Tech Forge.

ForgePOS is a local-first Windows desktop application for small and medium fast-food
restaurants offering **Takeaway**, **Delivery** and **Dine-in**. It is built with
Python, Tkinter/ttk and SQLite, and is designed to feel like familiar, dependable
Windows business software.

> **Current milestone — v0.1.0 · Sign-in & Administrator Welcome**
> This build contains the project structure, SQLite foundation, secure authentication,
> a themed login screen with first-run administrator setup, and the administrator
> welcome shell. All other modules are scaffolded as empty folders only.

---

## Tech stack

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.10+ | Main application |
| Desktop GUI | Tkinter + ttk | Windows desktop interface |
| UI styling | ttk themes (clam, custom styles) | Clean, traditional interface |
| Database | SQLite | Local database, no server |
| Database access | sqlite3 | Parameterised queries, migrations |
| Architecture | Modular Python packages | Feature-based modules |
| Reports | Matplotlib | Sales charts and analytics |
| PDF generation | ReportLab | Printable reports and vouchers |
| Excel export | OpenPyXL | Sales and report exports |
| Receipt printing | python-escpos | Thermal customer & kitchen slips |
| Image handling | Pillow | Product images, restaurant logo |
| Backup | shutil + sqlite3 backup API | Automatic daily backups |
| Authentication | hashlib (PBKDF2-HMAC-SHA256) | Salted password hashing |
| Activation | Machine fingerprint + signed license | Restrict to authorised PCs |
| Packaging | PyInstaller | Windows `.exe` |
| Version control | Git + GitHub | Source management |

---

## Project structure

```text
ForgePOS/
├── main.py                      # Application entry point
├── LICENSE                      # Proprietary license (National Tech Forge)
├── README.md
├── requirements.txt             # Full stack dependencies
├── pyproject.toml               # Package metadata + pytest config
│
├── assets/                      # Static branding assets
│   ├── icons/
│   ├── images/
│   └── logos/
├── backups/                     # Local backups (contents ignored by git)
├── config/                      # App configuration files (future)
├── database/
│   ├── migrations/              # Versioned SQL migration scripts
│   └── seeds/                   # Sample / demo data (future)
├── docs/                        # Brief, MVP, features, design documents
├── packaging/                   # PyInstaller spec and installer scripts
├── scripts/                     # Developer / maintenance scripts
├── src/forgepos/
│   ├── app.py                   # Application controller (view switching)
│   ├── config/paths.py          # Data directory, DB path, resource paths
│   ├── core/
│   │   ├── database.py          # SQLite connection + migration runner
│   │   ├── security.py          # PBKDF2 hashing + password policy
│   │   └── audit.py             # Audit log writer
│   ├── modules/
│   │   ├── auth/                # Sign-in, first-run admin setup
│   │   └── ...                  # dashboard, pos, sales, purchases, inventory,
│   │                            # udhaar, customers, reports, users, register,
│   │                            # printing, backup, activation, settings
│   └── ui/
│       ├── theme.py             # Palette, fonts, ttk styles
│       ├── login_view.py        # Login + first-run setup screen
│       ├── main_view.py         # Header, sidebar, welcome dashboard
│       └── widgets/             # Shared widgets (future)
└── tests/                       # pytest suite
```

---

## Getting started

Requirements: **Python 3.10+ on Windows 10/11** (Tkinter is included with the
python.org installer).

```powershell
# 1. Create and activate a virtual environment (recommended)
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install the full stack when you need it (optional for the login milestone)
pip install -r requirements.txt

# 3. Run ForgePOS
python main.py
```

### First run

The database is created automatically at `%LOCALAPPDATA%\ForgePOS\forgepos.db`
(override the folder with the `FORGEPOS_DATA_DIR` environment variable).

Because no default password is shipped, the login window opens in
**Create administrator account** mode on first launch:

1. Enter your full name, a username, and a password of at least 8 characters
   containing letters and digits.
2. The administrator account is created and you are returned to the sign-in form.
3. Sign in to open the **Welcome** screen.

After 5 failed attempts an account is locked for 5 minutes. Every login
success and failure is written to the `audit_logs` table.

### Run tests

```powershell
pytest
```

---

## Roadmap (MVP phases)

| Phase | Scope | Status |
|---|---|---|
| 1 | Database, login, first-run admin, permissions | **In progress** — login & admin done |
| 2 | Products, categories, customers, tables | Planned |
| 3 | POS order flow and cart | Planned |
| 4 | Checkout, payments, thermal printing | Planned |
| 5 | Sales history and order recall | Planned |
| 6 | Register open/close controls | Planned |
| 7 | Purchases, suppliers, stock | Planned |
| 8 | Udhaar, employee advances, expenses | Planned |
| 9 | Reports, backup, activation | Planned |
| 10 | QA, installer, training | Planned |

See [`docs/02_PROJECT_MVP.md`](docs/02_PROJECT_MVP.md) for the full scope.

---

## Git workflow

- `main` is the deployable branch and is pushed to
  `https://github.com/muhdfhdkhan/Forge-POS.git`.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/):
  `feat(scope): ...`, `fix(scope): ...`, `docs: ...`, `test: ...`, `chore: ...`.
- Every logical change is committed and pushed separately.

---

## License

Proprietary — Copyright © 2026 National Tech Forge. All Rights Reserved.
See [`LICENSE`](LICENSE).
