# ForgePOS — Complete Features & Working Modules
This document describes what each module does, how a user operates it, its business rules, and how modules connect.

> **Status — v1.0.0:** This is the module design reference; the shipped release implements
> it with a few as-built differences: navigation is a top horizontal bar (Dashboard, POS,
> Orders, Sales, Products, Purchases, Customers, Udhaar, Reports, Register, Users & Roles,
> Settings), the logo file is stored in settings only, and printing sends raw ESC/POS to
> the configured Windows printer with preview mode when no printer is set. See the
> [README](../README.md) for the as-built feature list, demo video, build and installer
> instructions.

## 1. Application shell and navigation

### Layout
- Traditional Windows desktop layout.
- Top title bar: restaurant name, current user, register status, date/time.
- Left navigation: Dashboard, POS, Sales, Purchases, Inventory, Udhaar, Customers, Reports, Users, Settings.
- Main workspace: one module at a time.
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

## 4. POS module

### 4.1 POS workspace
Three persistent regions:
- Left: order type buttons — Takeaway, Delivery, Dine-in.
- Center: category tabs, product search and product grid/list.
- Right: cart, discount, charges, totals and checkout.

Takeaway is selected by default on a new order. Remember the current order type only for the current order; do not silently carry a previous customer's delivery/table details into a new order.

### 4.2 Product browsing
- Category filter.
- Search by product name, short code or barcode if supported.
- Product card displays name and price; image is optional.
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
- Customer ledger.
- Print ledger.
- Walk-in Customer is a protected default record and cannot be deleted.

## 6. Checkout and payments

### Payment dialog
- Cash
- Card
- Bank transfer
- Online payment
- Udhaar/credit (permission controlled)
- Split payment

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
- Restaurant logo/name/address/phone
- Invoice number
- Date/time
- Cashier
- Order type and table/delivery label
- Customer if applicable
- Item / quantity / rate / amount
- Subtotal, discount, delivery, tax, total
- Payment split and balance
- Footer and National Tech Forge attribution, configurable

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
- Reprint should be labelled as reprint.
- Kitchen reprint and customer reprint permissions can differ.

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

### Employee advance
- Select employee.
- Record advance/loan with date, amount and reason.
- Record repayment.
- Show outstanding amount and printable ledger.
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
- Expense summary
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
- Name, logo, address, phone, currency, receipt footer.

POS:
- Default order type, product grid size, search behavior, discount rules, delivery fee, order number prefix.

Tables:
- Table list, capacity, active status.

Printing:
- Receipt width, customer printer, kitchen printer, copies, kitchen price visibility, test print.

Register:
- Closing time, reminder, grace period, variance approval, reopen permission.

Backup:
- Destination folder, schedule, retention, last backup, backup now, restore.

Security:
- Password policy, inactivity timeout, activation status.

## 18. Backup and restore

- Store database in `%PROGRAMDATA%` or `%LOCALAPPDATA%` according to install policy.
- Use SQLite online backup API.
- Schedule daily backup; if app is closed at scheduled time, run a missed backup on next launch.
- Save dated backups to selected folder.
- Retain configurable number of backups.
- Validate with SQLite integrity check.
- Restore only as admin; close active DB connections, create pre-restore backup, restore, validate and reopen.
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

## 20. Audit and diagnostics

Audit events include:
- Login failures
- Price changes
- Discounts above threshold
- Order cancellation
- Sale void/reversal
- Purchase void
- Stock adjustment
- Udhaar adjustment
- Register close/reopen
- User/permission changes
- Settings changes
- Backup/restore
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
