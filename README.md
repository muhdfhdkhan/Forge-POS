# ForgePOS

**Fast-food restaurant POS & management system for Windows** — built by National Tech Forge.

ForgePOS is a local-first Windows desktop application for small and medium fast-food
restaurants offering **Takeaway**, **Delivery** and **Dine-in**. It is built with
Python, Tkinter/ttk and SQLite, and is designed to feel like familiar, dependable
Windows business software.

> **Current milestone — v0.1.0 · Core POS & Management Workspace**
> This build contains the SQLite foundation, secure authentication and role-based
> permissions, and a full offline workspace: dashboard, POS order entry and checkout,
> open-order management, sales history, products & categories, customers, register
> shifts, users & roles, and restaurant settings. Printing, reports, purchasing,
> inventory operations, expenses, backups and activation are still scaffolded.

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
| Money handling | Integer paisa (`decimal.Decimal` for tax) | Exact totals, no float drift |
| Authentication | hashlib (PBKDF2-HMAC-SHA256) | Salted password hashing |
| Image handling | Pillow | Planned: product images, restaurant logo |
| Receipt printing | python-escpos | Planned: thermal customer & kitchen slips |
| Reports | Matplotlib | Planned: sales charts and analytics |
| PDF generation | ReportLab | Planned: printable reports and vouchers |
| Excel export | OpenPyXL | Planned: sales and report exports |
| Backup | shutil + SQLite backup API | Planned: automatic daily backups |
| Activation | Machine fingerprint + signed license | Planned: restrict to authorised PCs |
| Packaging | PyInstaller | Planned: Windows `.exe` |
| Version control | Git + GitHub | Source management |

The current build runs on the Python standard library alone. Everything in
`requirements.txt` beyond pytest is installed only when those upcoming modules are
needed.

---

## Project structure

```text
ForgePOS/
├── main.py                      # Application entry point
├── run.bat                      # Double-click Windows launcher
├── LICENSE                      # Proprietary license (National Tech Forge)
├── README.md
├── requirements.txt             # Full stack dependencies (future modules + pytest)
├── pyproject.toml               # Package metadata + pytest config
│
├── assets/                      # Static branding assets (future)
├── backups/                     # Local backups (future)
├── config/                      # App configuration files (future)
├── database/
│   ├── migrations/
│   │   ├── 001_create_auth_tables.sql   # Users, roles, audit logs
│   │   └── 002_operations.sql           # Settings, catalogue, customers, shifts, orders...
│   └── seeds/                   # Sample / demo data (future)
├── docs/                        # Brief, MVP, features, design documents
├── packaging/                   # PyInstaller spec and installer scripts (future)
├── scripts/                     # Developer / maintenance scripts (future)
├── src/forgepos/
│   ├── app.py                   # Application controller + AppServices wiring
│   ├── __init__.py              # APP_NAME, __version__
│   ├── config/paths.py          # Data directory, DB path, resource paths
│   ├── core/
│   │   ├── audit.py             # Transactional audit log writer
│   │   ├── database.py          # SQLite connection + migration runner (WAL)
│   │   ├── errors.py            # ForgeError, PermissionDenied
│   │   ├── money.py             # Paisa <-> rupee helpers, half-up tax rounding
│   │   └── security.py          # PBKDF2 hashing + password policy
│   ├── modules/
│   │   ├── auth/                # Sign-in, first-run admin, lockout, permissions
│   │   ├── settings/            # Restaurant profile, tax, receipt, auto-close settings
│   │   ├── products/            # Categories and products
│   │   ├── customers/           # Registered customers and walk-in default
│   │   ├── register/            # Shifts, cash movements, auto-close rule
│   │   ├── orders/              # Orders, cart validation, payments, checkout, sales
│   │   ├── users/               # Staff accounts and roles
│   │   └── ... (gitkeep)        # pos, sales, dashboard, inventory, purchases,
│   │                            # udhaar, reports, printing, backup, activation
│   └── ui/
│       ├── theme.py             # Palette, fonts, ttk styles
│       ├── login_view.py        # Login + first-run setup screen
│       ├── main_view.py         # Top header, horizontal nav, page swapping, watchdog
│       ├── widgets/dialogs.py   # ModalDialog base + form helpers
│       └── pages/               # One page per module + dialogs (see below)
└── tests/                       # pytest suite (178 tests)
```

---

## Getting started

Requirements: **Python 3.10+ on Windows 10/11** (Tkinter is included with the
python.org installer).

```powershell
# Option A: double-click run.bat (uses .venv, then py -3, then python)

# Option B: from a terminal
python main.py

# Optional editable install (adds the `forgepos` command)
pip install -e .
```

Installing `requirements.txt` is not required for this milestone.

### First run

The database is created automatically at `%LOCALAPPDATA%\ForgePOS\forgepos.db`
(override the folder with the `FORGEPOS_DATA_DIR` environment variable).

Because no default password is shipped, the login window opens in
**Create administrator account** mode on first launch:

1. Enter your full name, a username, and a password of at least 8 characters
   containing letters and digits.
2. The administrator account is created and you are returned to the sign-in form.
3. Sign in to open the **Dashboard** workspace.

After 5 failed attempts an account is locked for 5 minutes. Every login success and
failure is written to the `audit_logs` table.

Default records are seeded by migration 002: five roles, default settings, six
product categories, a **Walk-in Customer** record and eight dining tables
(`T-01` … `T-08`). No sample products or users are created.

### Run tests

```powershell
pytest
```

---

## Workspace overview

### Shell and navigation

After sign-in the workspace shows a slim two-row top header instead of a sidebar:

- **Row 1** — `FP` badge, restaurant name (from Settings), the app subtitle,
  a live register badge (`REGISTER OPEN` / `REGISTER CLOSED`), the signed-in
  user with role, a ticking clock, and **Logout**.
- **Row 2** — a dark horizontal navigation bar with only the modules the signed-in
  user's permissions allow.
- **Body** — the selected page, fully expanded.

Opening a page the user's role does not permit shows a "Page unavailable" card
instead of the page. A role with no modules gets a "No modules assigned" message.
The shell also runs a 30-second watchdog that applies the register auto-close rule.

| Nav item | Permission | Module |
|---|---|---|
| Dashboard | `dashboard.view` | Today's sales, register state, open orders, tables, stock alerts, payment mix, credit outstanding, recent sales, quick actions |
| POS | `pos.use` | Product grid with search/category filter, Takeaway / Delivery / Dine-in, customer picker, cart, discounts, hold/edit/open orders, checkout |
| Orders | `orders.manage` | Open orders with type filter, open in POS, cancel with mandatory reason, recent completed sales |
| Sales | `sales.view` | Completed invoices with date/type/search filters, totals summary, sale detail with items and payments |
| Products | `products.manage` | Product and category management (add/edit/deactivate, stock, price, SKU, description) |
| Customers | `customers.manage` | Registered customer directory with add/edit/deactivate, phone, address, notes |
| Register | `shifts.manage` | Open/close shifts, expected vs counted cash, cash movements, shift history, auto-close rule display |
| Users & Roles | `users.manage` | Staff accounts, role assignment, activate/deactivate, password reset |
| Settings | `settings.manage` | Restaurant profile and logo path, currency, receipt footer/width, tax, auto-close rule, backup folder |

Additional permissions exist for future screens: `sales.void` and `reports.view`.
Seeded roles:

| Role | Permissions |
|---|---|
| Administrator | Everything |
| Manager | All workspace modules except Users & Settings |
| Cashier | Dashboard, POS, Orders, Sales, Customers, Register |
| Kitchen Staff | Dashboard |
| Accountant | Dashboard, Sales |

### Operating rules

Detailed rules live in the service layer, not the screens:

- **Money** is stored as integer paisa (1 rupee = 100 paisa) and formatted with
  the configured currency symbol.
- **Order totals**: `subtotal` → `discount` (≤ subtotal) → `tax` on
  `(subtotal − discount)` rounded half-up to the nearest paisa → plus
  `delivery charge` for Delivery orders only → `total`.
- **Save / hold order** (`pos.use`; `orders.manage` when editing): requires an
  open shift, validates stock without deducting it, merges identical product and
  note lines, auto-fills blank customer fields from a registered customer, requires
  name + phone + address on Delivery, requires a table on Dine-in and allows only
  one open order per table. Editing keeps the unit price captured when the order
  was started.
- **Checkout** runs in one `BEGIN IMMEDIATE` transaction: re-checks and deducts
  stock (writing `inventory_movements` rows), records payments (cash, card, bank
  transfer, credit/udhaar; split payments allowed), adds cash-movement rows for
  the cash portion, applies credit to the customer's balance and requires a
  registered, active, non-default customer for any credit amount. Cash overpayment
  shows change; the invoice number is `INV-00001` style and the order becomes
  `completed` with separate paid and due amounts. Zero-total orders skip payment.
- **Credit sales** track the amount due on the order and on the customer record.
- **Cancellation** is only possible for open orders and requires a reason; it frees
  the table. Completed sales are never edited, cancelled or deleted in this build.
- **Register shifts**: at most one open shift. Expected cash = opening float + all
  recorded cash movements (sales, cash in/out). Closing requires a note whenever
  counted cash differs from expected cash. When auto-close is enabled in Settings,
  an open shift is closed automatically once `closing_time + grace minutes` has
  passed, provided the shift was opened before that cutoff. Auto-closed shifts
  record expected cash only (`counted` and `difference` stay blank), store the
  reason as `auto` and write a `shift.auto_closed` audit entry as `system`.
- **Audit log**: sign-in attempts, account and permission changes, settings
  changes, catalogue/customer edits, register shifts and order/cancel/checkout
  events are recorded.

---

## Roadmap (MVP phases)

| Phase | Scope | Status |
|---|---|---|
| 1 | Database, login, first-run admin, permissions | **Done** |
| 2 | Products, categories, customers, tables | **Done** |
| 3 | POS order flow and cart | **Done** |
| 4 | Checkout, payments, thermal printing | **In progress** — checkout & payments done; receipts planned |
| 5 | Sales history and order recall | **Done** |
| 6 | Register open/close controls | **Done** |
| 7 | Purchases, suppliers, stock | Planned — operations tables scaffolded, sales consume stock |
| 8 | Udhaar, employee advances, expenses | Planned — customer credit is tracked on credit sales |
| 9 | Reports, backup, activation | Planned — settings store logo and backup folder |
| 10 | QA, installer, training | Planned |

See [`docs/02_PROJECT_MVP.md`](docs/02_PROJECT_MVP.md) for the full scope.

---

## Testing

The pytest suite (178 tests) covers password hashing and policy, database
migrations, authentication and lockout, role permissions, settings validation,
products/categories, customers, register shifts and auto-close, and the full order
lifecycle including totals, split payments, credit sales and cancellation.

```powershell
pytest
```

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
