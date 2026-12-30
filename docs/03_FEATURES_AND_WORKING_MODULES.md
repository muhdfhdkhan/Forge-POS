# ForgePOS — Complete Features & Working Modules
This document describes what each module does, how a user operates it, its business rules, and how modules connect.

> **Status — v1.0.0:** This is the module design reference; the shipped release implements
> it with a few as-built differences: navigation is a top horizontal bar (Dashboard, POS,
> Orders, Sales, Products, Purchases, Expenses, Customers, Udhaar, Reports, Register,
> Users & Roles, Settings), the restaurant logo is validated and copied into the ForgePOS
> data folder (shown in the header, the receipt preview and printed on customer receipts),
> and printing auto-detects raw ESC/POS thermal printers versus Windows GDI rendering for
> office, PDF and OneNote printers (with a manual override in Settings), using preview
> mode when no printer is set. POS opens full screen; a **Dine-in Orders** rail button opens a popup
> listing only open dine-in orders; the dine-in flow saves first (with a larger blue
> **Save Order** button) and then offers a kitchen slip or new order; the
> checkout popup is a simple Cash / Online / Udhaar chooser; Dashboard and Reports include
> charts; customers and employees each have a ledger view; products can be flagged
> made-to-order; business expenses have a dedicated Expenses module linked from Dashboard
> and POS (quick **Add Expense**), and Profit & Loss is included in Reports. See the
> [README](../README.md) for the as-built feature list, demo video, build and installer
> instructions.

## 1. Application shell and navigation

### Layout
- Traditional Windows desktop layout.
- Top title bar: restaurant name, current user, register status, date/time.
- Top horizontal navigation (as built): Dashboard, POS, Orders, Sales, Products, Purchases, Expenses, Customers, Udhaar, Reports, Register, Users & Roles, Settings.
- Main workspace: one module at a time. POS hides the header and navigation to use the
  whole window; an **Exit Full Screen** / **Full Screen** button on the POS rail toggles
  them back, and opening any other page restores them.
- Use familiar menus, tabs, grids, labelled fields and confirmation dialogs.
- Keep important actions as text-labelled buttons; icons are optional helpers, never the only label.
- Avoid animated transitions, hidden gestures, oversized empty cards and unnecessary dashboards.

### Common behavior
- F2: product search focus (if not used by another control).
- F4: payment dialog from POS.
- F8: customer search (configurable).
- Esc: close current dialog without losing saved data.
- Enter: activate focused default button where safe.
- Always show clear success/error messages.
- Confirm destructive or financial actions.

## 2. Login and first-run setup

### First launch
1. Check application data directory and database.
2. If no database exists, create schema and migration version.
3. Show setup wizard.
4. Collect restaurant name, address, phone, logo and currency.
5. Create first administrator with a strong password.
6. Configure receipt width and printer later or during setup.
7. Show register opening screen.

### Login
- Username and password.
- Password stored as secure hash.
- Failed attempt message should not reveal whether username exists.
- Optional inactivity lock.
- Logout returns to login without closing register automatically.
- Record login/logout and failed authentication events.

## 3. Dashboard

Show only useful operational information:
- Register open/closed and current cashier.
- Today's sales total.
- Number of orders.
- Cash/card/online/credit split.
- Active dine-in tables.
- Running delivery/takeaway orders.
- Low-stock count.
- Quick buttons: New Order, Open Orders, Close Register.

Dashboard figures are read-only summaries and must come from recorded transactions.
As built, the Dashboard also draws three charts above recent sales — **Last 7 Days
Sales** (line), **Today's Payment Mix** (donut) and **Top Products Today** (horizontal
bar) — and offers quick **Add Expense** and **Expenses** actions alongside
open-register / new-order actions. **Add Expense** opens the shared expense dialog and
records into the Expenses module; **Expenses** opens the Expenses page.

## 4. POS module

### 4.1 POS workspace
Three persistent regions in a full-screen workspace (shell header/nav hidden):
- Left rail: order type buttons — Takeaway, Delivery, Dine-in; selected dine-in table
  with **Change Table**; quick actions (Dine-in Orders, Open Orders, Sales Records,
  Add Expense, Expenses, **Exit Full Screen**). **Dine-in Orders** opens a popup listing
  only open dine-in orders; choose one to load it into the POS cart. **Add Expense** uses
  the shared dialog and writes into the Expenses module; **Expenses** opens the Expenses
  page.
- Center: category filter, product search and large 3-column product tiles.
- Right: cart, discount, charges, totals and checkout.

Takeaway is selected by default on a new order. Remember the current order type only for the current order; do not silently carry a previous customer's delivery/table details into a new order.

As built, the Dine-in button opens a table picker: type a table number (`3`, `T-3`,
`Table 03` all normalise to `T-03`) or click a Free/Occupied table tile. Choosing an
occupied table opens its running order (asking first only when the cart has items);
cancelling the picker leaves the current order type and table unchanged. The save
button reads **Save Order** for a new dine-in order, **Update Order** when editing, and
**Hold Order** otherwise; for dine-in it is larger and blue (`DineIn.TButton`). Saving a
dine-in order first stores it, then a popup offers
**Print Kitchen Slip** (styled preview/print dialog) or **New Order**; the order stays
open until payment is taken.

### 4.2 Product browsing
- Category filter.
- Search by product name, short code or barcode if supported.
- Product card displays name and price; image is optional. As built, cards are large
  tiles and made-to-order products show *Made to order* and are always addable.
- Unavailable/disabled products cannot be added.
- Product modifiers/variants may include size, add-ons, spice level and notes.
- Price is captured as a snapshot when the item is added; changing the menu price later must not change an existing order line.

### 4.3 Cart
Each line contains:
- Product and variant
- Quantity
- Unit price
- Line discount if permitted
- Special instruction
- Line total
Actions:
- Plus/minus quantity
- Direct quantity entry
- Remove line
- Clear order (confirmation)
- Add note

Cart summary:
- Subtotal
- Item/order discount
- Delivery charge
- Tax (only if configured)
- Rounding adjustment (if configured)
- Grand total
- Amount paid
- Balance due

Use integer arithmetic for currency. Define rounding policy in settings.

### 4.4 Takeaway
- Default customer: Walk-in Customer.
- No table popup.
- Optional customer selection.
- Optional promised pickup time and order note.
- Save as running order or proceed to checkout.
- Show last five takeaway orders and all currently active takeaway orders in recall panel.

### 4.5 Delivery
Required/optional fields configured by owner:
- Customer name
- Phone
- Delivery address
- Delivery charge
- Delivery note / landmark
- Rider name (optional)
- Expected dispatch time (optional)

If customer exists, select it and prefill details. Delivery charge is part of order total and must be reported separately. Show last five completed and all active delivery orders. Never mark a delivery as completed solely because a receipt printed.

### 4.6 Dine-in and table management
Table fields:
- Table code/number
- Display name
- Seating capacity (optional)
- Active/inactive

Table states:
- Available
- Occupied
- Bill requested
- Reserved (optional future feature)

Behavior:
- Selecting available table creates a running order linked to it.
- Selecting occupied table opens its existing active order.
- Only one active order per table unless manager enables split-table support.
- Saving order leaves table occupied.
- Checkout completes the sale and frees the table.
- Canceling an order requires a reason and frees the table only after cancellation is confirmed.
- Moving a table is a manager/cashier permission and records old/new table.

### 4.7 Order recall
Tabs: Takeaway, Delivery, Dine-in.
- Active orders first.
- Last five completed orders beneath or in a separate history tab.
- Search by order number, customer, phone or table.
- Status, age, total and cashier shown.
- Open, add items, edit permitted fields, print token, settle bill.
- Completed sales are not reopened as editable unpaid orders. A manager can create a linked correction/reversal or a new follow-up order.

## 5. Customer module

Fields:
- Customer code
- Name
- Phone
- Address
- Notes
- Opening balance only during migration with audit trail
- Active/inactive

Features:
- Add/edit/search customer.
- Customer order history.
- Current credit balance.
- Customer ledger (as built: **View Ledger** on the Customers page opens a read-only
  ledger dialog, available with `customers.manage` or `udhaar.manage`).
- Print ledger.
- Walk-in Customer is a protected default record and cannot be deleted (its ledger
  view is available and empty).

## 6. Checkout and payments

### Payment dialog
- Cash
- Card
- Bank transfer
- Online payment
- Udhaar/credit (permission controlled)
- Split payment

As built, the POS checkout popup is a simple three-choice dialog for the full total:
**Cash** (cash received pre-filled to the total with live *Change to give* / *Short
by*), **Online** (stored as bank transfer with an optional reference) and **Udhaar**
(pick an active registered customer or add one with **New Customer**; the customer's
current udhaar balance is shown). The underlying `checkout` service still supports
cash, card, bank and credit payments and split tenders.

For each tender:
- Method
- Amount
- Reference number where relevant
- Received amount and change for cash

Rules:
- Total tender must equal total due for a fully paid sale.
- Credit amount must be attached to a customer.
- Split payments create separate payment rows.
- Change is not recorded as revenue.
- Payment reversal requires authorized correction workflow.
- Checkout is atomic: either sale, items and payments all save, or none save.

### Duplicate protection
- Lock checkout button while processing.
- Generate unique checkout request key.
- Recheck order status in the database inside transaction.
- If already completed, show existing invoice rather than creating a second sale.

## 7. Printing

### Customer receipt
- Thermal Invoice Design (80 mm roll, auto height, 72 mm printable width, zero page
  margin, black on white only, dashed 1 px dividers; 58 mm fallback uses 32 columns)
- Centred business name, address line/city and one or two phone numbers (comma-separated
  phone setting), followed by `Paid` or `Unpaid` status; `Paid` is printed only once a
  completed sale has recorded payment and nothing is due
- `Token# {token}` left with order type right; Order ID, `dd/mm/yy hh:mm am/pm` date,
  Invoice#, User and Order Type rows
- Centred **Order Detail** table: Item (wraps), Qty (right, no wrap), Rate (right, no
  wrap, thousands separator), Total (right, no wrap, thousands separator); item notes
  appear as wrapped lines under the item name
- `Sub Total`, optional Discount / Delivery Charge / Tax rows, `GRAND TOTAL`; for paid
  orders `Payment Mode : {mode}` with received amount, `Change Due`, `Paid At` in
  `dd-mm-yyyy hh:mm:ss am/pm` and `Paid By`. Unpaid orders hide Payment Mode, Change
  Due, Paid At and Paid By
- Centred **Customer Detail** with default `Walk-In`, `Order-Taker` and `Printed` time;
  reprints keep original order and paid times and refresh only the printed time
- Centred complaint heading and contact phone (first configured restaurant phone)
- Fixed footer: `Software Developed by National Tech Forge`, `Visit us on`,
  `https://nationaltechforge.netlify.app/`
- Optional restaurant logo above the header (ESC/POS raster or GDI bitmap)

### Kitchen token
- Large token number
- Order type and table/customer reference
- Item and quantity
- Variant/modifiers
- Special instructions
- Time
- No prices by default (setting may enable them)

### Print dialog
Buttons: Customer Receipt, Kitchen Token, Both, Print Later, Cancel.
- Print failures must not roll back completed sale.
- Store print job status, printer and attempt time.
- Kitchen-slip reprints are labelled `*** REPRINT ***`; customer reprints keep the
  original order and paid times and refresh the `Printed` timestamp.
- Kitchen reprint and customer reprint permissions can differ.
- As built, a saved open/dine-in order can be sent to the kitchen before payment via
  `PrintService.print_kitchen_slip` and the styled `KitchenSlipDialog` (preview with
  **Change Printers** for `settings.manage` users and a **Print** button). First print
  needs `pos.use`, reprint needs `sales.view`; cancelled orders are rejected. Failures
  are shown inline in the dialog and logged in `print_jobs`.
- As built, print transport auto-detects thermal receipt printers (`raw` ESC/POS) versus
  office/virtual printers (`gdi` Windows driver); Settings > Printing method can force
  Auto, raw ESC/POS or GDI graphics. Raw output uses the PC437 code page, default line
  spacing, bold emphasis and retries partial spooler writes; GDI output renders a
  zero-margin 72 mm (80 mm paper) or 48 mm (58 mm paper) fixed-width column with dashed
  separators, 12/13/15 px-equivalent body/strong/title weights, logos and automatic
  pagination. Long restaurant/supplier names and item names wrap instead of truncating,
  and the test page shows the printer, method and date.

## 8. Sales module

List columns:
- Invoice
- Date/time
- Order type
- Table/customer
- Cashier
- Subtotal
- Discount
- Total
- Payment status
- Sale status

Filters:
- Today, yesterday, week, month, custom range
- Order type
- Payment type
- Cashier
- Status
- Customer
- Invoice number

Actions:
- View details
- Print/reprint receipt
- Reprint kitchen token
- Export list
- Void/reverse with reason and permission
- Correct sale through controlled adjustment

A completed sale must not be silently edited or deleted. If business policy requires an edit, create an auditable correction that reverses affected payment, stock and customer-credit effects and creates corrected records. Preserve original values.

## 9. Product and category management

Category:
- Name, sort order, active flag.

Product:
- SKU/code, name, category, selling price, optional image, description, active/available flag, kitchen routing, tax category.
- As built: **Made to order** flag (`products.made_to_order`, migration 004) for items
  like pizzas that do not track stock — stock is forced to zero, and stock checks,
  deductions/restorations, stock filters/reports and purchases skip them.
- Optional variants and add-ons.
- Minimum price/discount policy.
- Product can be hidden from POS without deleting historical data.

Price changes affect new orders only. Sale item snapshots preserve historical price/name.

## 10. Purchases and suppliers

### Supplier
- Name, phone, address, contact person, notes, opening balance (controlled migration).
- Supplier ledger and purchase history.

### Purchase entry
Header:
- Supplier
- Supplier invoice/reference
- Date/time
- Notes
- Payment method
- Paid amount
- Remaining payable

Lines:
- Stock item
- Quantity
- Unit
- Rate
- Discount/tax if configured
- Line total

Workflow:
1. Create draft.
2. Add lines.
3. Review totals.
4. Save draft or post purchase.
5. Posting creates stock-in movements and supplier payable/payment records.
6. Print purchase voucher.
7. Corrections use reversal/void with reason.

Purchase is an expense/cost in business reporting, but do not count a purchase as an operating expense and inventory asset simultaneously without a defined accounting policy. For a simple shop, reports should clearly distinguish stock purchases, non-stock expenses and cash paid.

## 11. Inventory

Stock item:
- Name, code, category, unit (kg, gram, litre, ml, piece, pack), reorder level, active flag.

Functions:
- Stock in from posted purchases.
- Stock out for wastage, staff use or approved adjustment.
- Stock transfer (future).
- Physical stock count.
- Low-stock report.
- Stock ledger by item/date/reference/user.

Recipe deduction (phase 2):
- Recipe maps menu product/variant to ingredient quantities.
- Define unit conversions and yield/wastage.
- Deduct only when sale is completed, reverse on valid sale reversal.
- Test recipe calculations before enabling.
- Never deduct stock from a draft/running order.

## 12. Udhaar / credit

### Customer credit
- Credit sale adds debit to customer account.
- Payment received adds credit.
- Adjustment requires reason and permission.
- Ledger shows opening balance, reference, debit, credit and running balance.
- Credit limit optional; warn/block when exceeded.
- As built: the Udhaar page includes inactive accounts by default (muted rows marked
  *Inactive*) with an **Include inactive** toggle; every customer (including Walk-in)
  has a read-only ledger view reachable from the Customers page too.

### Employee advance
- Select employee.
- Record advance/loan with date, amount and reason.
- Record repayment.
- Show outstanding amount and printable ledger.
- As built: inactive staff are included by default in the Udhaar list, and every user
  (including the administrator) has a read-only ledger view via **View Ledger** on the
  Users & Roles page (`get_employee_account` / `get_employee_ledger` allow
  `users.manage` or `udhaar.manage`; mutations need `udhaar.manage`).
- Do not treat employee advance as customer sale.

## 13. Expenses

Separate non-stock business expenses:
- Rent
- Electricity
- Gas
- Internet
- Repairs
- Transport
- Other

Fields: category, date, amount, paid-from account/register, payee, notes, attachment reference (optional). Cash expenses require open register and create cash movement. Non-cash expenses require method/reference.

As built, expenses live in a dedicated module (`forgepos.modules.expenses.ExpenseService`)
with its own **Expenses** navigation page (permission `purchases.manage`); the Purchases
page keeps only the Purchases and Suppliers tabs. The Expense page filters by date range,
category, paid-from (Cash/Bank), status (Posted/Void/All statuses) and search text, and
lists posted total and void count. **Record Expense** and **Edit Selected** open the
shared `ExpenseDialog` in create/edit mode; **Void Selected** asks for a mandatory
reason. Double-clicking a posted row opens it for editing.

Lifecycle rules:
- Expenses are never deleted. Posted expenses can be edited, and can be voided with a
  required reason; voiding sets status `void`, stores `void_reason`, `voided_at` and
  `voided_by`, and writes an audit entry (`expense.updated` / `expense.voided`).
- A **Cash** expense requires an open register shift and writes a negative `expense`
  cash movement. Editing a cash expense updates that movement; changing Cash to Bank
  deletes the drawer movement; changing Bank to Cash requires an open shift and writes a
  new negative movement. Cash amount/method edits are blocked once the original shift is
  closed, while description/category/payee/notes remain editable.
- Voiding a cash expense refunds it into the currently open shift as a positive `deposit`
  movement with `reference_type='expense_void'` (an open shift is required if the original
  cash expense affected the drawer).
- Voided expenses remain visible under the Void / All statuses filters and are excluded
  from the Expense Summary report and Profit & Loss.
- The shared **ExpenseDialog** is opened from the Expenses page, the Dashboard
  **Add Expense** action and the POS rail **Add Expense** action; both Dashboard and POS
  also provide an **Expenses** shortcut that opens the module page. The legacy
  `PurchaseService` expense methods remain as thin delegates for compatibility.

## 14. Cash register

### Opening
- One open session per terminal.
- Cashier and opening time.
- Opening cash.
- Optional opening denomination count.

### Movements
- Cash sale
- Cash refund/reversal
- Purchase cash payment
- Expense
- Udhaar collection
- Cash in/out
- Owner deposit/withdrawal

Each movement has source reference, amount, user, timestamp and reason.

### Closing
Expected cash = opening cash + cash received − cash paid out, based on actual cash movements. Non-cash tenders are excluded.
- Enter counted cash.
- Calculate difference.
- Require note for variance.
- Print closing report.
- Lock register.
- Manager reopen requires reason and audit event.

Scheduled closing time:
- Show warning before close.
- At time, stop starting new orders or checkout according to configured grace policy.
- Do not automatically invent counted cash or silently finalize session.
- Manager can extend/reopen with audit record.

## 15. Reports

- Daily sales summary
- Sales by date range
- Sales by order type
- Sales by product
- Sales by category
- Sales by cashier
- Payment method summary
- Discount report
- Voided/reversed sales
- Purchase summary and detail
- Supplier balance
- Stock on hand
- Stock movement
- Low stock
- Customer ledger and outstanding credit
- Employee advance ledger
- Expense summary (posted expenses only; voided expenses are excluded and noted)
- Profit & Loss statement
- Register opening/closing and variance
- Gross margin estimate when item costs/recipes are configured

Report filters:
- Date from/to
- Order type
- User
- Customer/supplier
- Category/product
- Payment method

Outputs: on-screen preview, print, PDF and Excel. Historical reports can be viewed while register is closed. Operational reports should clearly state the date/time and filters.

As built, reports with a chartable series also show a chart panel above the preview
(bar, line, horizontal bar or donut, drawn with the stdlib Tk `ChartCanvas`); the panel
is hidden for reports without chartable data.

As built there are 21 report definitions, including **Profit & Loss** (date range only).
The P&L statement uses rows Section / Line Item / Amount:
- **Revenue**: Gross Sales − Discounts + Delivery Charges = Net Sales; sales tax collected
  is shown as a memo in the summary and excluded from revenue.
- **Cost of Sales**: Cost of Goods Sold estimated from each product's latest posted
  purchase unit cost (sold units without a purchase cost are noted), then Gross Profit.
- **Operating Expenses**: posted expenses from the Expenses module grouped by category,
  Total Operating Expenses, and **Net Profit / (Loss)**.
- The summary also reports completed sales count, sales tax collected and net profit
  margin (`-` when net sales is zero). Voided expenses are excluded from Profit & Loss,
  and notes explain tax exclusion, estimated COGS and expense void exclusion.

## 16. Users, roles and permissions

Permissions are action-based:
- Open POS
- Create order
- Apply discount
- Discount above limit
- View sales
- Reprint receipt
- Edit running order
- Void completed sale
- Manage products
- Post purchase
- Adjust stock
- Give customer credit
- Record employee advance
- Open/close register
- Reopen register
- View reports
- Export reports
- Manage users
- Change settings
- Backup/restore
- View audit log

The UI may hide unauthorized buttons, but every service operation must also enforce permission checks.

## 17. Settings

Restaurant:
- Name, logo, address (line and city), phone (one number or two comma-separated), currency.

POS:
- Default order type, product grid size, search behavior, discount rules, delivery fee, order number prefix.

Tables:
- Table list, capacity, active status.

Printing:
- Printing method (Auto / Thermal raw ESC/POS / Windows printer driver), receipt width,
  customer printer, kitchen printer, copies, kitchen price visibility, test print.

Register:
- Closing time, reminder, grace period, variance approval, reopen permission.

Backup:
- Destination folder, schedule, retention, last backup, backup now, restore, and
  **Upload Backup & Restore…** to restore from a backup file anywhere on the PC.

Security:
- Password policy, inactivity timeout, read-only activation status and the fixed
  activation recipient (`tomxyz020@gmail.com`). Activation e-mail delivery uses a
  built-in no-credential GForms HTTPS relay; no Gmail App Password, SMTP, owner-email or
  config-file setup is exposed in Settings.

## 18. Backup and restore

- Store database in `%PROGRAMDATA%` or `%LOCALAPPDATA%` according to install policy.
- Use SQLite online backup API.
- Schedule daily backup; if app is closed at scheduled time, run a missed backup on next launch.
- Save dated backups to selected folder.
- Retain configurable number of backups.
- Validate with SQLite integrity check.
- Restore only as admin; close active DB connections, create pre-restore backup, restore, validate and reopen.
- Upload backup and restore (Settings > Backups & Restore > **Upload Backup & Restore…**):
  an administrator chooses a ForgePOS `.db` file from anywhere on the PC. The file is
  validated first (permission, SQLite integrity check, presence of ForgePOS tables) with
  inline errors for invalid/foreign files, confirmed by the user, then copied through the
  SQLite backup API into the managed backup folder as
  `forgepos-YYYYMMDD-HHMMSS-uploaded.db` (collision suffix `-2`, etc.; the original file
  is never modified). The upload is audited as `backup.uploaded`; restore then creates a
  `-pre-restore` safety backup of the live database and restores the uploaded copy
  (audited as `backup.restored`), re-applies migrations and asks the user to sign in
  again. A file already managed in the backup folder is not duplicated.
- Optional external drive/cloud folder can be selected by owner, but cloud synchronization is not included in local-only MVP.

## 19. Activation and ownership

- National Tech Forge issues signed license file.
- App calculates a stable, privacy-conscious machine fingerprint from selected Windows/hardware identifiers.
- License includes product, customer/license ID, fingerprint, issue date and optional expiry.
- App verifies signature using embedded public key.
- Private signing key remains outside source repository and deployed app.
- Provide activation request/export and license import workflow.
- Hardware replacement/Windows reinstall requires support reactivation.
- Avoid relying on a single MAC address or disk serial, which can change or be spoofed.
- Explain in license terms that machine binding is an access-control measure, not absolute anti-copy protection.

Implemented activation flow:
- Fresh first run on a computer registers silently: a hidden `.forgepos-install` marker is
  written beside the program and a signed hardware-bound `.forgepos.lic` record is written
  to the data folder.
- When the program folder is copied to another computer, the marker travels but the
  hardware-bound record does not match, so the activation screen appears.
- **Send OTP** sends a random 6-digit code directly to the fixed recipient
  `tomxyz020@gmail.com` through the no-credential GForms HTTPS relay
  (`https://gforms.org/ajax/tomxyz020@gmail.com`). No Gmail App Password, SMTP account or
  sender config file is needed. The recipient cannot be changed from Settings, and
  Settings shows activation status only.
- On the relay's very first submission to the fixed address, GForms sends the owner a
  one-time **Activate form** link and holds the submission; clicking it delivers the held
  code and activates the form for all future immediate deliveries. ForgePOS keeps the
  pending OTP record in that case and tells the owner to click the link.
- The code is hashed in a signed OTP record bound to the machine fingerprint, valid for
  10 minutes, single-use, 5 attempts, 60-second resend cooldown. Entering it writes a new
  hardware-bound record for that computer.
- A legacy `activation_config.json` in an old program folder is still treated as a
  copied-install gate but is no longer generated or needed for sending.
- Release packaging strips `.forgepos-install`, `activation_config.json`,
  `.forgepos.lic` and `.forgepos-otp.json` from the shipped folder.

## 20. Audit and diagnostics

Audit events include:
- Login failures
- Price changes
- Discounts above threshold
- Order cancellation
- Sale void/reversal
- Purchase void
- Expense record, update and void
- Stock adjustment
- Udhaar adjustment
- Register close/reopen
- User/permission changes
- Settings changes
- Backup/restore (including backup upload)
- Activation change

Each record: user, action, entity type/id, timestamp, reason, and safe before/after summary. Never log passwords or license private keys.

## 21. Error handling and recovery

- Friendly message for cashier; technical detail goes to log.
- Database busy: retry briefly and show clear message if still blocked.
- Printer offline: save sale, queue/retry print.
- App crash: recover saved running orders on restart.
- Backup failure: preserve previous backup and notify administrator.
- Low disk space: warn before disk fills.
- Do not swallow exceptions silently.

## 22. Operational roles

Cashier:
- Login, open assigned register, create/recall orders, checkout, print, view permitted history.

Kitchen:
- View/print token; update preparation status if enabled.

Manager:
- Approve discounts, corrections, voids, stock adjustments, register reopen and view reports.

Owner/Admin:
- Full setup, users, licensing, backup/restore and all reports.
