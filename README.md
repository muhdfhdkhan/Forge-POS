# ForgePOS

**Fast-food restaurant POS & management system for Windows** — built by National Tech Forge.

ForgePOS is a local-first Windows desktop application for small and medium fast-food
restaurants offering **Takeaway**, **Delivery** and **Dine-in**. It is built with
Python, Tkinter/ttk and SQLite, and is designed to feel like familiar, dependable
Windows business software. Everything runs offline on one computer — no server, no
internet connection and no cloud account are required.

> **Current release — v1.0.0**
> Complete offline restaurant workspace: full-screen POS with a dine-in table picker,
> save-first kitchen-slip flow and simple Cash / Online / Udhaar checkout, printing
> (customer receipts, kitchen slips, purchase vouchers, reports), open orders, sales
> history with reopen/void, products & categories including made-to-order items,
> suppliers, purchases, stock, a dedicated Expense module linked to POS and P&L, customers,
> customer udhaar and employee advance ledgers, dashboard and report charts, 21 reports
> (including Profit & Loss) with CSV/PDF/Excel export, register shifts, users & roles,
> settings, scheduled backups / upload & restore / software reset, and machine-bound
> activation with e-mailed OTP. Ships with a Windows installer and a portable zip.

---

## Demo video

[![Watch the ForgePOS product demo](docs/demo/forgepos-demo-poster.png)](docs/demo/forgepos-demo.mp4)

▶ **[Watch the ForgePOS demo video](docs/demo/forgepos-demo.mp4)** — 89 seconds, 1280×720,
recorded from the real application.

The walkthrough covers: sign-in → dashboard → open orders → POS order entry and split
payment → receipt / kitchen-slip print dialog → sales history with reopen / void →
products → purchases, suppliers & expenses → customers → udhaar payment & employee
advances → reports preview & export → register shifts → users & roles → settings,
printing and backups → and the activation screen shown when the ForgePOS folder is
copied to another computer (Send OTP → 6-digit code e-mailed to the owner → activated).

---

## Feature highlights

- **POS & checkout** — full-screen workspace (header and navigation hidden, with an
  **Exit Full Screen** toggle), large product tiles with search and category filter,
  Takeaway / Delivery / Dine-in, a dine-in table picker (type a number such as `3` or
  `T-03`, or click a table tile; occupied tables open their running order), save-first
  dine-in flow (saved order popup offers **Print Kitchen Slip** or **New Order**),
  customer picker, discounts, hold / edit / recall orders, and a simple checkout popup
  with **Cash** (received amount auto-filled, live change), **Online** and **Udhaar**
  (choose or quickly add the customer). A **Dine-in Orders** button on the POS rail opens
  a popup listing only open dine-in orders so staff can resume a running table order.
- **Made-to-order products** — mark items such as pizzas as *Made to order*; they skip
  stock tracking, stock checks and stock reports while still selling normally on POS.
- **Printing** — customer receipt, kitchen slip (on sale completion, or for a saved
  open/dine-in order before payment), purchase voucher, report print and test page.
  Automatic transport sends raw ESC/POS to thermal receipt printers and renders through
  the Windows printer driver (GDI) for office, PDF and OneNote printers, with a manual
  Printing method override in Settings. The customer receipt follows the Thermal
  Invoice Design (80 mm, 72 mm printable content, zero page margin, black on white,
  dashed dividers): centred business header, Paid/Unpaid status, token, order and
  invoice metadata, an Item / Qty / Rate / Total table with wrapping item names, Sub
  Total and GRAND TOTAL, payment mode/received/change for paid sales (hidden when
  unpaid), customer and order-taker details, complaint contact, and the fixed National
  Tech Forge footer. Dates use 12-hour am/pm formats, reprints refresh only the printed
  time, and the optional restaurant logo is printed above the header (also shown in the
  receipt preview). Kitchen slips keep the `*** REPRINT ***` banner. With no printer
  selected the text is shown as a preview and the job is logged; a printer failure never
  loses a sale.
- **Purchases, suppliers & stock** — supplier directory, stock purchases (linked
  products or free-text items) that raise stock in one transaction, purchase voids that
  reverse stock and supplier payables. Business expenses live in their own module.
- **Expenses module** — a dedicated **Expenses** page for Rent, Electricity, Gas,
  Internet, Repairs, Transport and Other expenses with date/category/method/status/search
  filters, **Record Expense**, **Edit Selected** and **Void Selected**; cash expenses pay
  from the open register shift, edits keep the drawer movement in step, and voids refund
  cash into the open shift without deleting history. The shared **Add Expense** dialog on
  the Dashboard and POS rail records into this same module (and POS has an **Expenses**
  shortcut); voided expenses are excluded from Expense Summary and Profit & Loss.
- **Dashboard & report charts** — the Dashboard shows a 7-day sales line chart, a
  today's payment-mix donut and a top-products bar chart; Reports draws a chart above
  the preview for reports with a chartable series (bar, line, horizontal bar or donut).
- **Udhaar & ledgers** — customer credit ledger (credit sales, payments, adjustments)
  and employee advance ledger (advances, repayments, adjustments), plus read-only
  **View Ledger** dialogs from the Customers and Users & Roles pages so every customer
  and employee account has its own ledger. Balances are derived from ledger entries and
  never overwritten; inactive accounts are shown by default in the Udhaar lists.
- **Sales history & correction** — filter completed invoices, inspect items and
  payments, reprint receipts/kitchen slips, **reopen** a sale back onto the POS for
  editing, or **void** it with a mandatory reason. Reversal restores stock, refunds
  cash, credits back udhaar, frees the table and keeps the invoice number.
- **Reports** — 21 built-in reports across sales, payments, discounts, voids,
  purchases, supplier balances, stock, low stock, stock movements, customer/employee
  ledgers, expenses, **Profit & Loss** and register shifts. Preview on screen, print, or
  export to **CSV, PDF or Excel**.
- **Backups, upload & restore, reset** — one-click backup, one or more daily scheduled
  backup times, any folder on the computer (or the default data `backups` folder),
  retention pruning, missed slots caught up on next launch, admin-only restore of a
  managed backup or an **uploaded backup file** from anywhere on the PC (validated and
  stored as an uploaded copy first) with a pre-restore safety backup and integrity
  checks, and a password-confirmed software reset.
- **Activation & licensing** — a hidden install marker + hardware-bound signed record
  are created silently on first run. If the program folder is copied to another
  computer, ForgePOS asks for a one-time code e-mailed to the owner's Gmail address.
  No complicated license server — just Send OTP → check the owner's inbox → enter the
  6-digit code.
- **Safety by design** — no default password, PBKDF2-HMAC-SHA256 hashed passwords,
  5-attempt lockout, role permissions enforced in services (never just hidden in the
  UI), integer-paisa money, transactional checkout and audit logging of critical
  actions.

---

## Tech stack

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.10+ (tested on 3.12) | Application runtime |
| Desktop GUI | Tkinter + ttk | Windows desktop interface |
| UI styling | ttk theme (clam) + custom styles | Compact traditional business UI |
| Database | SQLite (WAL mode) | Local embedded database |
| DB access | `sqlite3` + versioned SQL migrations | Parameterised queries, schema upgrades |
| Money | Integer paisa (`decimal.Decimal` for tax) | Exact totals, no float drift |
| Auth | `hashlib` PBKDF2-HMAC-SHA256 + HMAC signing | Passwords and signed activation files |
| Receipt printing | Raw ESC/POS (`winspool.drv`) + Windows GDI (`gdi32`) fallback/rendering | Thermal receipts plus office, PDF and OneNote printers |
| PDF export | ReportLab | Printable report PDFs |
| Excel export | OpenPyXL | Report `.xlsx` workbooks |
| CSV export | `csv` (stdlib) | Report `.csv` files |
| Backups | SQLite online backup API + `shutil` | Consistent live backups and restore |
| Activation | Hardware fingerprint + Gmail SMTP (`smtplib`) | E-mailed OTP on copied installs |
| Packaging | PyInstaller (onedir) + Inno Setup 6 | `.exe` folder, portable zip, installer |
| Testing | pytest | 339 service, core and helper tests |
| Icons / demo tooling | Pillow (not required at runtime) | Brand icon and demo video frames |

Runtime exports use ReportLab and OpenPyXL lazily, so the app starts even before those
packages are installed; install `requirements.txt` for full functionality and builds.

---

## Install on Windows

### Option A — Windows installer

Build artifacts are produced under `release/` (gitignored):

```text
release\ForgePOS-Setup-1.0.0.exe      # Windows installer (per-user, no admin rights)
release\ForgePOS-1.0.0-portable.zip   # Unzip anywhere and run ForgePOS.exe
```

- Installs per-user to `%LOCALAPPDATA%\Programs\ForgePOS` (no UAC prompt).
- Creates a Start Menu shortcut and an optional desktop shortcut.
- Program data (database, backups) lives in `%LOCALAPPDATA%\ForgePOS` and is **kept**
  when the program is uninstalled; the runtime activation files in the program folder
  are removed by the uninstaller.

### Option B — Portable zip

Unzip `ForgePOS-1.0.0-portable.zip` to any folder and run `ForgePOS.exe`. The same
folder can be copied to another computer — on first launch there, ForgePOS shows the
activation screen and e-mails a one-time code to the owner's address.

### Option C — Run from source

Requirements: **Python 3.10+ on Windows 10/11** with Tkinter (included in the
python.org installer).

```powershell
python -m pip install -r requirements.txt

# double-click run.bat, or from a terminal:
python main.py

# optional editable install (adds the `forgepos` command)
python -m pip install -e .
```

### Build the installer yourself

Requirements: Python 3.10+ with `requirements.txt` installed (includes PyInstaller)
and **Inno Setup 6** (ISCC found on PATH or in its default install folder).

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1

# options
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -SkipTests
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -SkipInstaller
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -SkipPortableZip
```

The script reads the version from `src/forgepos/__init__.py`, runs pytest, builds
`dist\ForgePOS\ForgePOS.exe` with `packaging\forgepos.spec`, zips the folder into
`release\ForgePOS-<version>-portable.zip`, and compiles
`release\ForgePOS-Setup-<version>.exe` with `packaging\ForgePOS.iss`.

Bundled into the frozen build: SQL migrations, `assets/` (including the app icon),
ReportLab, OpenPyXL and Pillow. The exe icon and Windows version resource come from
`assets\icons\forgepos.ico` and `packaging\version_info.txt` — keep the version in
`src/forgepos/__init__.py`, `pyproject.toml` and `packaging\version_info.txt` in step.

---

## First run

The database is created automatically at `%LOCALAPPDATA%\ForgePOS\forgepos.db`
(override the folder with the `FORGEPOS_DATA_DIR` environment variable; tests and the
demo also use `FORGEPOS_INSTALL_DIR` and `FORGEPOS_MACHINE_ID`).

1. **First launch on this computer** registers the install silently — a hidden
   `.forgepos-install` marker is written beside the program and a signed hardware-bound
   record `.forgepos.lic` is written to the data folder.
2. Because no default password is shipped, the login window opens in
   **Create administrator account** mode: enter full name, username, and a password of
   at least 8 characters containing letters and digits. You are returned to the
   sign-in form.
3. Sign in to open the **Dashboard** workspace.

After 5 failed attempts an account is locked for 5 minutes. Every login success and
failure is written to `audit_logs`.

Default records come from the migrations: five roles, default settings, six product
categories, a **Walk-in Customer** record and eight dining tables (`T-01` … `T-08`).
No sample products or users are created.

### Activating a copied installation

When the ForgePOS program folder is copied to a different computer, the startup gate
shows **Activate this computer**:

1. The owner configures **Owner e-mail**, Gmail address, **Gmail App Password** and
   SMTP host/port in **Settings → Security & Activation** on the original computer, then
   clicks **Save Settings** or **Send Test Email** (which saves the fields and writes the
   config first, then sends a test message). A valid App Password is the 16-character
   password generated by Google with 2-Step Verification turned on — a normal Gmail
   password is rejected. This writes a signed `activation_config.json` into the program
   folder that travels with a copied folder (the app password is stored obfuscated,
   never in plain text).
2. On the new computer, press **Send OTP**. ForgePOS e-mails a random 6-digit code to
   the owner's Gmail address (shown masked on screen, e.g. `ow***@gmail.com`).
3. Enter the code and press **Activate ForgePOS**. The code is valid for 10 minutes,
   can be used once, allows up to 5 attempts and has a 60-second resend cooldown.
4. On success the computer is bound to this install record and the normal sign-in
   screen opens — the same restaurant data, users and settings are right there.

If the e-mailed code cannot be sent because no config was carried over, copy
`activation_config.json` from the original program folder into the new one.

If sending fails with *Gmail rejected the sign-in*, generate a fresh Google App Password
(Google Account → Security → 2-Step Verification → App passwords) and enter it in
**Settings → Security & Activation**, then press **Send Test Email**. The built
installer and portable zip never include `.forgepos-install` or `activation_config.json`
from the build machine: each PC creates its own marker on first launch and carries only
the owner's e-mail configuration when the program folder is copied.

---

## Workspace overview

### Shell and navigation

After sign-in the workspace shows a slim two-row top header instead of a sidebar:

- **Row 1** — the restaurant logo (or the `FP` badge when no logo is set), restaurant
  name (from Settings), the app subtitle, a live register badge (`REGISTER OPEN` /
  `REGISTER CLOSED`), the signed-in user with role, a ticking clock and **Logout**.
- **Row 2** — a dark horizontal navigation bar with only the modules the signed-in
  user's permissions allow.
- **Body** — the selected page, fully expanded. **POS opens full screen**: the header
  and navigation bar are hidden so the product grid, rail and cart use the whole
  window; **Exit Full Screen** / **Full Screen** on the POS rail toggles them back.

Opening a page the role does not permit shows a "Page unavailable" card instead of
the page. A role with no modules gets a "No modules assigned" message. A 30-second
watchdog applies register auto-close, runs due scheduled backups, and refreshes the
register/dashboard pages when something changes behind the user.

| Nav item | Permission | What it does |
|---|---|---|
| **Dashboard** | `dashboard.view` | Today's sales, register state, open orders, table status, stock alerts, payment mix, udhaar outstanding, **sales / payment-mix / top-products charts**, recent sales and quick actions (including **Add Expense** and **Expenses**) |
| **POS** | `pos.use` | Full-screen product tiles with search/category filter, Takeaway / Delivery / Dine-in, table picker, customer picker, cart, discounts, hold/edit/open orders, save-first dine-in kitchen slip flow, simple checkout and payment |
| **Orders** | `orders.manage` | Open orders with type filter, open in POS, cancel with mandatory reason, recent completed sales |
| **Sales** | `sales.view` | Completed invoices with date/type/search filters and totals; sale details with items, payments, **Reprint**, **Reopen for Edit** and **Void Sale** |
| **Products** | `products.manage` | Products and categories: add/edit/deactivate, SKU, price, stock, description, **Made to order** flag; stock edits write inventory movements |
| **Purchases** | `purchases.manage` | Tabs for **Purchases** (new purchase, view/print voucher, void) and **Suppliers** (add/edit/deactivate, balances); business expenses are in the dedicated **Expenses** module |
| **Expenses** | `purchases.manage` | Business expenses: record, filter by date/category/paid-from/status/search, edit posted expenses, void with reason (cash refunded to the open shift); posted expenses feed reports and Profit & Loss |
| **Customers** | `customers.manage` | Registered customer directory with add/edit/deactivate, phone, address, notes, udhaar balance and **View Ledger** |
| **Udhaar** | `udhaar.manage` | Tabs for **Customer Udhaar** and **Employee Advances**: ledgers, receive payment / record advance / repayment / adjustments; inactive accounts included by default |
| **Reports** | `reports.view` | 21 reports (including **Profit & Loss**) with filters, on-screen preview, **chart panel** for chartable series, **Print** and **Export…** (CSV, PDF, Excel) |
| **Register** | `shifts.manage` | Open/close shifts, expected vs counted cash, variance note, cash movements in the shift, shift history, auto-close rule display |
| **Users & Roles** | `users.manage` | Staff accounts, role assignment, activate/deactivate, password reset and **View Ledger** (employee advance ledger) |
| **Settings** | `settings.manage` | Restaurant profile, receipt/currency, tax, register closing, printing, backups & restore (including **Upload Backup & Restore…**), software reset, security & activation |

Additional permissions: `sales.void` (reopen/void completed sales) and `reports.view`.

Seeded roles (migration 003 grants the expansion permissions):

| Role | Permissions |
|---|---|
| Administrator | Everything |
| Manager | Dashboard, POS, Orders, Sales (incl. reopen/void), Products, Customers, Purchases, Udhaar, Reports, Register |
| Cashier | Dashboard, POS, Orders, Sales (view only), Customers, Udhaar, Register |
| Kitchen Staff | Dashboard |
| Accountant | Dashboard, Sales (view), Reports |

---

## Modules in detail

### Dashboard
Today's completed sales, order count, register state, open-order count, active tables,
low/out-of-stock products, payment mix, udhaar outstanding and recent sales, with
quick actions to open the register, start a POS order, jump to open orders, record an
expense or open the **Expenses** module. Three chart cards sit above recent sales: **Last 7 Days Sales** (line),
**Today's Payment Mix** (donut) and **Top Products Today** (horizontal bar).

### POS and payments
- POS opens **full screen** with the shell header and navigation hidden; use **Exit
  Full Screen** / **Full Screen** on the left rail to toggle. Products are large 3-column
  tiles with search and category filter; made-to-order products show *Made to order* and
  can be added freely.
- Opens on **Takeaway**. **Delivery** collects name, phone, address and delivery charge
  (auto-filled from a selected registered customer). **Dine-in** opens the **table
  picker**: type a table number (`3`, `T-3`, `Table 03` all match `T-03`) or click a
  table tile (Free / Occupied). Choosing an occupied table opens its running order;
  cancelling leaves the current order type and table unchanged. The rail shows the
  selected table and a **Change Table** button.
- Clicking a product adds it to the cart; quantity +/−, remove line, fixed or
  percentage discount (within limits), live subtotal/discount/delivery/tax/total.
- **Dine-in save flow**: for dine-in orders the save button is larger and blue and reads
  **Save Order** (or **Update Order** when editing). Saving a dine-in order first stores
  it, then a popup offers **Print Kitchen Slip** (opens the styled kitchen-slip preview
  dialog, with **Change Printers** for users who can manage settings and a **Print**
  button) or **New Order**. The order stays open until payment is taken.
- **Dine-in Orders rail button**: opens a popup that lists only currently open dine-in
  orders (order number, table, item count, customer, total, saved time). Double-click or
  select an order and press **Open Order** to load it back into the POS; takeaway,
  delivery and completed orders are never shown there.
- **Rail quick actions**: **Add Expense** opens the shared Expense dialog and records
  the expense into the Expenses module; **Expenses** opens the Expenses page directly;
  the **Add Expense** button on the Dashboard records into the same module, and the
  Dashboard also has an **Expenses** quick action.
- **Checkout popup**: total due and three large buttons — **Cash** (cash received
  pre-filled to the total, with live *Change to give* / *Short by*), **Online**
  (optional transfer reference) and **Udhaar** (choose an active registered customer
  from the list, see their current balance, or add one with **New Customer**). The sale
  completes with `checkout(..., customer_id=...)`; the POS still keeps the underlying
  service's split-payment support.
- After completing a sale, the **Sale Complete** dialog shows the invoice summary, a
  print choice (**Do not print / Customer receipt / Kitchen slip / Both** — default
  from settings), a live text preview of exactly what the printer would receive, a
  **Change Printers** shortcut to Settings, and a **Print** button. The outcome
  (printed / preview / failed with reason) is shown in the POS status line.

### Printing
- Formats: 80 mm (48 columns) or 58 mm (32 columns), set in Settings.
- Transport auto-detection: thermal/receipt printers (XP-, Xprinter, Gprinter, POS-80,
  EPSON TM-, Star, Bixolon, Generic / Text, etc.) receive raw ESC/POS via the Windows
  spooler; office printers, Microsoft Print to PDF and OneNote are rendered through the
  Windows GDI driver as a zero-margin 72 mm (80 mm paper) or 48 mm (58 mm paper)
  content column with a fixed-width font, 12/13/15 px-equivalent body/strong/title
  weights, dashed dividers and automatic pagination. The **Printing method** setting in
  Settings can force **Auto**, **Thermal (raw ESC/POS)** or **Windows printer driver
  (graphics)**. Raw output selects the PC437 code page, default line spacing and bold
  emphasis, and handles partial spooler writes cleanly.
- Layout: long restaurant/supplier names, addresses and item names wrap instead of
  truncating; the item table keeps Qty, Rate and Total right aligned without wrapping,
  and every line stays inside 48 columns (80 mm) or 32 columns (58 mm). The test page
  shows the printer, selected printing method and date at the configured width.
- Customer receipt layout: centred business name/address/phones and Paid/Unpaid status;
  token and order type; Order ID/Date, Invoice#/User and Order Type; Order Detail table
  (Item, Qty, Rate, Total) with item notes; Sub Total, optional Discount/Delivery
  Charge/Tax and GRAND TOTAL; for paid orders Payment Mode, received amount, Change Due,
  Paid At and Paid By (unpaid orders hide these payment fields); Customer Detail with
  Walk-In default, Order-Taker and Printed time; complaint contact; and the fixed
  National Tech Forge developer footer. The optional restaurant logo is printed above
  the header. Reprints keep the original order and paid timestamps and update only the
  printed time. Kitchen slips never include the logo and keep the `*** REPRINT ***`
  banner.
- Kitchen slip lists order number, type, table/customer, items and notes (prices are
  optional via the "Show prices on kitchen slips" setting). `PrintService.print_kitchen_slip`
  prints a slip for a saved open order (first print needs `pos.use`; reprints need
  `sales.view`); cancelled orders are rejected. The outcome is logged as
  `printed` / `preview` / `failed` in `print_jobs`.
- No printer configured means preview-only. Every attempt is written to `print_jobs`;
  failures are audited and never interrupt the sale. Kitchen-slip reprints are marked as
  reprints, and printer errors are reported inline without a duplicated full stop.
- Purchase vouchers and generated reports can also be printed; Settings has a
  **Print Test Page** button and a printer list refreshed from Windows.

### Orders and sales correction
- Open orders can be edited in POS, held, or cancelled with a reason (which frees the
  table).
- Completed sales can be corrected from **Sales → Sale Details** (requires
  `sales.void`, an open register shift and a sale that belongs to the same open shift):
  - **Reopen for Edit** reverses the sale (stock restored, cash refunded, udhaar
    credited back, payments removed) and puts the order back on the POS as open so a
    corrected version can be checked out.
  - **Void Sale** reverses the same effects and cancels the sale permanently while
    keeping its invoice number for audit.
  - Both require a typed reason and write an audit entry with the refunds/stock
    restored. Sales history and the **Voided / Cancelled Sales** report show the result.

### Products, categories and stock
- Product and category CRUD with activate/deactivate, duplicate-SKU protection,
  sorting order and price ≥ 0.
- **Made to order** (migration 004 `products.made_to_order`): tick this for items such
  as pizzas. Made-to-order products always have stock 0 and are skipped by stock checks,
  stock deduction/restoration, stock filters/reports and purchases; they remain sellable
  on POS without a stock limit.
- Stock is a quantity on the product. Direct stock edits in the product dialog write an
  `inventory_movements` adjustment row; sales deduct stock and purchases add stock in
  the same transaction as the order/purchase. Out-of-stock products are disabled in POS.
- Threshold-based low stock list on the dashboard and in reports.

### Purchases and suppliers
- **Suppliers**: name, contact person, phone, address, notes, active flag.
- **Purchases**: supplier (optional), invoice reference, date, lines (product-linked
  lines add stock; free-text lines record cost only), quantity, unit, unit cost, paid
  from **Cash / Bank / Credit (payable)**. Creating a purchase updates stock, writes
  `inventory_movements` (`purchase`) and records payables for credit purchases;
  voiding requires a reason and reverses stock (never below zero) and payables.

### Expenses
- Dedicated module (`forgepos.modules.expenses.ExpenseService`) with its own
  **Expenses** navigation page (permission `purchases.manage`); the Purchases page keeps
  only Purchases and Suppliers tabs.
- Fields: category (Rent, Electricity, Gas, Internet, Repairs, Transport, Other),
  description, amount, paid from **Cash / Bank**, payee, notes. Expenses are never
  deleted; posted records can be corrected and can be voided with a required reason.
- **Cash** expenses need an open register shift and write a negative `expense` cash
  movement. Editing a cash expense updates that movement (or removes it when changed to
  Bank); changing Bank to Cash needs an open shift and writes a new movement. Cash
  amount/method edits are blocked once the original shift is closed; non-cash fields
  (description, payee, notes, category) stay editable.
- **Voiding** a posted expense marks it `void` with the reason and audit trail; a cash
  expense is refunded into the currently open shift as a positive `deposit` movement
  (`reference_type='expense_void'`). Voided expenses stay visible under the **Void** /
  **All statuses** filters but are excluded from Expense Summary and Profit & Loss.
- The shared **ExpenseDialog** supports create and edit modes and is opened from the
  Expenses page, the Dashboard **Add Expense** action and the POS rail **Add Expense**
  action; POS also has an **Expenses** button that opens the module page, and the
  Dashboard has an **Expenses** quick action. The legacy `PurchaseService` expense
  methods remain as thin delegates for compatibility.

### Customers
- Directory with search, add/edit, activate/deactivate, phone, address and notes;
  shows each customer's outstanding udhaar and a **View Ledger** button that opens the
  read-only customer ledger dialog (allowed with `customers.manage` or `udhaar.manage`).
  The system Walk-in Customer is locked (cannot be edited or deleted) and cannot be
  given credit, but still has an (empty) ledger view.

### Udhaar (customer credit and employee advances)
- **Customer Udhaar**: accounts list with balances and an **Include inactive** filter
  (on by default, inactive rows muted and marked *Inactive*); per-customer ledger with
  date, type, reference, debit, credit and running balance. **Receive Payment** accepts
  cash, card or bank transfer with optional reference/note; **Adjust Balance** requires
  a reason and an amount (positive increases the balance, negative reduces it).
- **Employee Advances**: staff accounts with outstanding balances and an **Include
  inactive** filter (on by default); record advance (cash/bank, reason, reference),
  repayment (cash/card/bank) and adjustments, each with a full ledger.
- **View Ledger** dialogs are also on the Customers and Users & Roles pages (read-only
  `CustomerLedgerDialog` / `EmployeeLedgerDialog`), so every customer and employee
  account has its own ledger; `get_customer_account`/`get_customer_ledger` allow
  `customers.manage` or `udhaar.manage`, and `get_employee_account`/`get_employee_ledger`
  allow `users.manage` or `udhaar.manage` (mutations still require `udhaar.manage`).
- Credit sales in POS, udhaar payments, adjustments, reopens and voids all post
  ledger entries inside their transactions, so balances always reconcile with history.

### Reports
All 21 reports accept the filters relevant to them (date range, order type, cashier,
customer, payment method, category, product, supplier, threshold, etc.) and can be
printed or exported from the screen. Exports are written to `.csv`, `.pdf`
(formatted A4 landscape with header/footer) or `.xlsx` (styled sheets). Reports with a
chartable series show a chart panel above the text preview (bar, line, horizontal bar
or donut, drawn with the built-in `ChartCanvas`); the panel stays hidden for reports
without chartable data.

| Group | Reports |
|---|---|
| Sales | Daily Sales Summary, Sales by Order Type, Sales by Product, Sales by Category, Sales by Cashier, Payment Method Summary, Discount Report, Voided / Cancelled Sales |
| Purchases & stock | Purchase Summary, Purchase Detail (Items), Supplier Balances, Stock on Hand, Stock Movements, Low Stock |
| Udhaar | Customer Outstanding Credit, Customer Ledger, Employee Advances, Employee Advance Ledger |
| Profit & Loss | Profit & Loss |
| Expenses & shifts | Expense Summary, Register Shifts & Variance |

Sales by Product estimates cost and margin from the latest purchase unit cost.

The **Profit & Loss** report (date range only) presents a statement:
- **Revenue**: Gross Sales − Discounts + Delivery Charges = Net Sales (sales tax
  collected is shown as a memo and excluded from revenue).
- **Cost of Sales**: Cost of Goods Sold estimated from each product's latest posted
  purchase unit cost (uncosted sold units are counted in a note) and Gross Profit.
- **Operating Expenses**: posted expenses from the Expenses module grouped by
  category, Total Operating Expenses, and **Net Profit / (Loss)**; the summary also
  shows completed sales, margin percentage and sales tax collected. Voided expenses
  are excluded.

### Register shifts
- At most one open shift; opening records the float.
- Expected cash = opening float + all recorded cash movements (cash sales, cash
  payments on udhaar/advances, refunds and reversals). The shift view lists every
  cash movement with its type, amount, staff and note.
- Closing requires a note whenever counted cash differs from expected cash.
- With auto-close enabled in Settings, an open shift is closed automatically after
  `closing_time + grace minutes`, provided it was opened before that cutoff; auto-closed
  shifts record expected cash only (`counted` and `difference` stay blank), reason
  `auto`, and a `shift.auto_closed` audit entry.

### Users and roles
- Create/deactivate staff accounts, assign roles, reset passwords (minimum 8 chars,
  letters and digits), edit full names. Accounts lock for 5 minutes after 5 failures.
- **View Ledger** opens the selected user's employee advance ledger (read-only).
- Permissions are enforced in the service layer; the UI simply hides what is not allowed
  and shows a denied message if a page is opened directly.

### Settings
One scrolling screen with a single **Save Settings** button:

- **Restaurant Profile** — name, phone, address and optional **logo** (PNG/JPG/BMP/GIF,
  up to 5 MB). **Browse…** validates the image and shows a preview; **Save Settings**
  copies it into `%LOCALAPPDATA%\ForgePOS\branding\` so it keeps working even if the
  original file moves, and it replaces the `FP` badge in the header and prints on
  customer receipts. **Remove** clears it after saving. Name, phone (comma-separate two
  numbers to print both) and address (line and city) appear in the header and on
  receipts.
- **Receipt & Currency** — currency code and symbol, receipt width (80 mm / 58 mm).
- **Tax** — tax on/off and percent, rounded half-up on the discounted subtotal.
- **Register Closing** — auto-close toggle, closing time (`HH:MM`), grace minutes.
- **Printing** — printing method (Auto / thermal raw ESC/POS / Windows printer driver),
  receipt printer and kitchen printer (from installed Windows printers), show prices on
  kitchen slips, default print behaviour, **Print Test Page**.
- **Backups & Restore** — automatic backups on/off, one or more daily backup times
  (comma-separated `HH:MM`, e.g. `14:00, 22:00`), retention count (1–365), backup
  folder (blank = `%LOCALAPPDATA%\ForgePOS\backups`), **Backup Now**,
  **Upload Backup & Restore…**, **Restore Selected**, **Refresh List**, and the backup
  file list.
- **Reset Software** — erases all data, settings and this PC's activation after a
  pre-reset safety backup; requires the administrator password and typing `RESET`.
- **Security & Activation** — current computer/install status, owner e-mail, Gmail
  address, 16-character Google App Password (blank keeps the saved one), SMTP host/port,
  **Send Test Email** (saves these activation fields and syncs `activation_config.json`
  first, then sends a test message with a clear App Password hint if Gmail rejects the
  login) and **Save Settings** (which also syncs `activation_config.json`).

---

## Backups, restore and reset

- **Backup Now** writes `forgepos-YYYYMMDD-HHMMSS.db` using the SQLite online backup
  API, verifies it with `PRAGMA integrity_check`, then atomically renames it into place.
- **Scheduled backups** run at each configured `HH:MM` while ForgePOS is open. A slot
  that passed while the app was closed runs once on the next watchdog tick or launch.
  Manual, scheduled, pre-restore and pre-reset runs are all recorded in `backup_runs`.
- **Retention** keeps the newest N ForgePOS backup files in the backup folder.
- **Restore** (admin only, from Settings) validates the chosen backup (integrity check +
  ForgePOS tables), writes a `-pre-restore` safety backup, copies the backup over the
  live database, re-applies migrations, and asks you to sign in again.
- **Upload Backup & Restore…** lets an administrator pick a ForgePOS `.db` backup from
  anywhere on the PC (for example a USB drive). The file is validated before any change,
  confirmed, copied through the SQLite backup API into the backup folder as
  `forgepos-YYYYMMDD-HHMMSS-uploaded.db` (the original file is never modified), added to
  the backup list, audited as `backup.uploaded`, then restored with a `-pre-restore`
  safety backup first. Invalid or foreign files are rejected with an inline error.
- **Software Reset** (admin only) saves a `-pre-reset` safety backup, wipes the database
  and local activation files, creates a fresh database and returns to first-run setup.

---

## Operating rules (enforced in the service layer)

- **Money** is stored as integer paisa (1 rupee = 100 paisa) and formatted with the
  configured currency symbol.
- **Order totals**: `subtotal` → `discount` (≤ subtotal) → `tax` on
  `(subtotal − discount)` rounded half-up to the nearest paisa → plus `delivery charge`
  for Delivery orders only → `total`.
- **Save / hold order** (`pos.use`; `orders.manage` when editing) requires an open
  shift, validates stock without deducting it (made-to-order products are skipped),
  merges identical product and note lines, auto-fills blank customer fields from a
  registered customer, requires name + phone + address on Delivery, requires a table on
  Dine-in and allows only one open order per table. Editing keeps the unit price
  captured when the order was started.
- **Checkout** runs in one `BEGIN IMMEDIATE` transaction: re-checks and deducts stock
  (writing `inventory_movements`; made-to-order products skipped), records payments
  (cash, card, bank, credit; split payments allowed in the service), adds cash movements
  for the cash portion, applies credit to the customer's udhaar ledger and requires a
  registered, active, non-default customer for any credit amount (`customer_id` can be
  set at checkout time). Cash overpayment shows change; the invoice number is
  `INV-00001` style and the order becomes `completed` with separate paid and due
  amounts. Zero-total orders skip payment. Repeated checkout clicks cannot create
  duplicate sales because checkout only accepts an `open` order.
- **Kitchen slips for open orders** (`print_kitchen_slip`) require `pos.use` for the
  first print and `sales.view` for a reprint; cancelled orders cannot be printed.
  Printer failures are logged and returned, never raised out of the print attempt.
- **Ledger permissions** — reading a customer ledger needs `udhaar.manage` or
  `customers.manage`; reading an employee ledger needs `udhaar.manage` or
  `users.manage`; recording payments/advances/adjustments still needs `udhaar.manage`.
- **Reopen/Void** require `sales.void`, an open shift, a reason, and a completed sale
  from that same shift; stock, cash, udhaar and table state are reversed in one
  transaction, and the invoice number is never reused (voids keep it on the cancelled
  order).
- **Purchases** update stock and supplier payable atomically; voids reverse them and
  are blocked if the stock has already been sold (stock never goes negative).
- **Expenses** require `purchases.manage`; cash expenses need an open shift, cash edits
  are locked once that shift closes, changing Bank to Cash needs an open shift, and a
  cash void refunds into the currently open shift. Voiding requires a reason and never
  deletes the record; voided expenses are excluded from reports and Profit & Loss.
- **Udhaar** balances are computed from ledger entries and can only be changed by
  payments, advances, repayments, adjustments (with reason) and sales/reversal events.
- **Backups** are verified with `PRAGMA integrity_check` before they replace the final
  file name; restore and reset always write a pre-safety backup first. Uploaded backups
  are validated as ForgePOS databases and copied into the managed backup folder before
  restore, leaving the chosen source file untouched.
- **Audit log**: sign-in attempts, account and permission changes, settings changes,
  catalogue/customer edits, register shifts, order/cancel/checkout, sale reopen/void,
  prints (failures), purchases, expense record/edit/void, udhaar movements,
  backups/upload/restore/reset and activation events are recorded.

---

## Project structure

```text
ForgePOS/
├── main.py                      # Application entry point
├── run.bat                      # Double-click Windows launcher
├── LICENSE                      # Proprietary license (National Tech Forge)
├── README.md
├── requirements.txt             # Runtime + packaging/test dependencies
├── pyproject.toml               # Package metadata + pytest config
│
├── assets/
│   └── icons/forgepos.ico|png   # App / installer / title-card brand icon
├── database/migrations/
│   ├── 001_create_auth_tables.sql       # Users, roles, audit logs
│   ├── 002_operations.sql               # Settings, catalogue, customers, tables, shifts, orders...
│   ├── 003_operations_expansion.sql     # Printing, purchases/expenses, udhaar ledgers, backups, activation...
│   ├── 004_made_to_order.sql            # products.made_to_order flag
│   └── 005_expense_lifecycle.sql       # expense status, void and update fields
├── docs/
│   ├── 01_PROJECT_BRIEF.md
│   ├── 02_PROJECT_MVP.md
│   ├── 03_FEATURES_AND_WORKING_MODULES.md
│   ├── DESIGN.md                        # Palette, type, layout, component rules
│   └── demo/forgepos-demo.mp4|png       # Product demo video + poster
├── packaging/
│   ├── forgepos.spec                    # PyInstaller onedir spec
│   ├── version_info.txt                 # Windows exe version resource (1.0.0)
│   ├── ForgePOS.iss                     # Inno Setup per-user installer
│   └── build_installer.ps1              # One-command tests + exe + zip + installer
├── src/forgepos/
│   ├── app.py                   # App controller: activation gate, login, workspace, services
│   ├── __init__.py              # APP_NAME, __version__ = "1.0.0"
│   ├── config/paths.py          # Data dir, DB path, install dir, activation files, backups dir
│   ├── core/
│   │   ├── audit.py             # Transactional audit log writer
│   │   ├── database.py          # SQLite connection + migration runner (WAL)
│   │   ├── errors.py            # ForgeError, PermissionDenied
│   │   ├── money.py             # Paisa <-> rupee helpers, half-up tax rounding
│   │   └── security.py          # PBKDF2 hashing, password policy, HMAC signing, code generation
│   ├── modules/
│   │   ├── auth/                # Sign-in, first-run admin, lockout, permissions
│   │   ├── settings/            # Profile, tax, receipt, printing, backup and SMTP settings
│   │   ├── products/            # Categories, products, stock movements
│   │   ├── customers/           # Registered customers and walk-in default
│   │   ├── register/            # Shifts, cash movements, auto-close rule
│   │   ├── orders/              # Orders, checkout, payments, reopen/void, sales history
│   │   ├── users/               # Staff accounts and roles
│   │   ├── printing/            # ESC/POS formatting, Windows spooler, print job log
│   │   ├── purchases/           # Suppliers, purchases, voids, stock-in
│   │   ├── expenses/            # Business expense record/edit/void and reporting link
│   │   ├── udhaar/              # Customer credit and employee advance ledgers
│   │   ├── reports/             # 21 reports (incl. Profit & Loss) + CSV/PDF/Excel writers
│   │   ├── backup/              # Backups, scheduling, retention, upload/restore, reset
│   │   └── licensing/           # Install marker, hardware fingerprint, OTP e-mail activation
│   └── ui/
│       ├── theme.py             # Palette, fonts, ttk styles
│       ├── login_view.py        # Login + first-run admin setup screen
│       ├── activation_view.py   # Copied-install "Activate this computer" screen
│       ├── main_view.py         # Top header, horizontal nav, page swapping, watchdog
│       ├── widgets/
│       │   ├── dialogs.py       # ModalDialog base, ReasonDialog, money parsers, form helpers
│       │   ├── receipt_dialog.py# Print choice + slip preview + outcome summary
│       │   ├── kitchen_slip_dialog.py # Styled kitchen slip preview/print dialog (open orders)
│       │   ├── expense_dialog.py# Shared record/edit Expense dialog
│       │   ├── ledger_dialog.py # Read-only customer / employee ledger dialogs
│       │   └── charts.py        # Stdlib Tk Canvas charts (bar, line, donut, hbar)
│       └── pages/               # dashboard, pos, orders, sales, products, purchases,
│                                # expenses, customers, udhaar, reports, register, users,
│                                # settings
└── tests/                       # pytest suite (18 files, 339 tests)
```

---

## Testing

```powershell
python -m pytest -q
```

Currently **339 tests** cover password hashing and policy, database migrations, auth
and lockout, role permissions, settings validation, products/categories and stock
movements (including made-to-order items), customers, register shifts and auto-close,
order totals, split payments, credit sales and cancellation, printing formats and job
logging (including kitchen slips for open orders, ESC/POS styling, transport
detection/override, GDI routing/failures and wrapped layouts), purchases, purchase voids, the
expenses module (record, edit, closed-shift protection, void/refund, filters and
permissions), udhaar and employee ledgers (including ledger access from customer/user
pages), dashboard/report chart specs, sales reopen/void, all 21 reports (including
Profit & Loss calculations and void exclusion) and their CSV/PDF/Excel exports,
scheduled backups/restore/upload restore/reset, activation/OTP rules, POS table lookup
and kitchen-slip status helpers, and the security helpers.

---

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Database, login, first-run admin, permissions | **Done** |
| 2 | Products, categories, customers, tables | **Done** |
| 3 | POS order flow and cart | **Done** |
| 4 | Checkout, payments, thermal printing | **Done** |
| 5 | Sales history, order recall, reopen/void | **Done** |
| 6 | Register open/close controls | **Done** |
| 7 | Purchases, suppliers, stock | **Done** |
| 8 | Udhaar, employee advances, dedicated Expenses module | **Done** |
| 9 | Reports, backup, activation/licensing | **Done** |
| 10 | QA, Windows installer, demo/training | **Done** — 339 tests, PyInstaller exe, Inno Setup installer, portable zip, demo video |

See [`docs/02_PROJECT_MVP.md`](docs/02_PROJECT_MVP.md) for the original MVP scope and
[`docs/03_FEATURES_AND_WORKING_MODULES.md`](docs/03_FEATURES_AND_WORKING_MODULES.md) for
the module design reference.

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
