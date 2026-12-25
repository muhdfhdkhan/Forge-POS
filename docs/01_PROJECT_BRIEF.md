# ForgePOS — Fast Food Restaurant POS & Management System
**Product owner:** Restaurant owner  
**Software developer:** National Tech Forge  
**Platform:** Windows desktop application  
**Proposed stack:** Python, Tkinter/CustomTkinter, SQLite  
**Currency:** PKR (configurable)  
**Document:** Project Brief

---

## 1. Project overview

ForgePOS is a simple Windows desktop application for a small-to-medium fast-food restaurant that offers dine-in, takeaway and delivery. It is designed for cashiers and restaurant staff who may have little or no computer experience.

The central workflow is deliberately short:

1. Open the register.
2. Select an order type (Takeaway is selected by default).
3. Select a table if Dine-in is chosen, or enter delivery details if Delivery is chosen.
4. Click food products to add them to the cart.
5. Review quantities, discount, charges and total.
6. Select a customer and payment method.
7. Complete the order and choose what to print.

The application should resemble familiar traditional Windows business software used in Pakistan: compact, practical, readable, predictable, and not dependent on animations or complex navigation.

## 2. Business problem

The restaurant currently needs one place to manage orders, customer bills, kitchen tokens, sales history, purchases, stock, credit (Udhaar), cash register sessions, users and reports. Manual registers and disconnected processes can cause missed orders, incorrect totals, untracked credit, stock confusion and difficulty reconciling cash.

ForgePOS consolidates these activities in a local desktop application.

## 3. Goals

- Complete common POS orders with very few clicks.
- Make Takeaway the default order type.
- Keep the product list and cart visible together.
- Allow dine-in orders to remain open against a table.
- Recall and edit running orders without creating duplicates.
- Print minimal customer receipts and kitchen tokens on 58mm or 80mm thermal printers.
- Maintain reliable sales, purchase, payment, cash and stock histories.
- Restrict sensitive actions through user permissions.
- Require an open register for operational transactions.
- Back up the database automatically and support manual restore.
- Protect licensed installations through a signed machine-bound activation file.
- Run locally without internet access.

## 4. Out of scope for the first release

- Multi-branch cloud synchronization.
- Online ordering website or customer mobile app.
- Third-party delivery platform integration.
- Payroll and full HR.
- FBR/POS tax integration unless separately specified and approved.
- Complex accounting/general ledger.
- Multi-computer simultaneous access through a shared SQLite database.
- Automatic ingredient deduction until recipes and units are configured and verified.

These can be added later without making the first release difficult to use.

## 5. Users and operating environment

| User | Typical work |
|---|---|
| Owner / Administrator | Full access, setup, reports, users, activation and backup |
| Manager | Sales oversight, purchases, stock, register and approved corrections |
| Cashier | POS, customer selection, checkout and permitted reprints |
| Kitchen staff | View/print kitchen tokens and update preparation status |
| Accountant | Purchases, expenses, Udhaar and reports |

Primary target is one Windows computer at the counter. The app should work offline. A future multi-terminal edition must use a proper central database/server or a client-server service; it must not place a SQLite database file on a network share and let multiple PCs write to it.

## 6. Main modules

1. Login and user access
2. Dashboard
3. POS
4. Order recall and table management
5. Sales
6. Customers
7. Products and categories
8. Purchases and suppliers
9. Inventory and stock movements
10. Udhaar / customer and employee advances
11. Cash register
12. Reports
13. Users, roles and permissions
14. Restaurant and hardware settings
15. Backup and restore
16. Machine activation
17. Audit log and application diagnostics

## 7. POS order types

### Takeaway
Default mode. No table selection. Customer defaults to Walk-in Customer. Cashier adds products and checks out.

### Delivery
Captures customer name, phone, address, delivery charge and optional delivery notes. Existing delivery orders can be recalled.

### Dine-in
Opens a table picker. Selecting an occupied table recalls its current open order. Selecting an available table creates a new running order. The cashier can save it and return later, add more items, or settle the bill.

## 8. Order and sale lifecycle

An **order** represents work in progress. A **sale** represents a financially completed checkout.

Suggested order statuses:
- Draft
- Running
- Preparing
- Ready
- Served / Dispatched
- Awaiting payment
- Completed
- Cancelled

Suggested sale statuses:
- Completed
- Partially refunded (future)
- Refunded (future)
- Voided / reversed

Do not treat saving a dine-in order as a completed sale. Create the sale and payment records inside one database transaction at checkout. A completed sale should not be physically deleted. Corrections should be recorded as void/reversal entries with reason, user, timestamp and audit history.

## 9. Printing requirements

Configurable printers:
- Customer receipt printer
- Kitchen printer

Print choices after checkout:
- Customer receipt only
- Kitchen token only
- Both
- Print later / reprint

Receipt widths: 58mm and 80mm. Print templates should be plain, compact and readable. The customer receipt includes restaurant identity, invoice/order number, date/time, order type, table/customer, item lines, subtotal, discount, delivery charge, tax if enabled, grand total, payment breakdown and footer. Kitchen token includes large order number, order type/table, item names, quantities, modifiers and kitchen notes. Do not print sensitive customer information on the kitchen token unless configured.

## 10. Register policy

Operational sales and cash-affecting transactions require an open register session. Opening records cashier, date/time and opening cash. Closing calculates expected cash from recorded movements and asks the cashier to enter counted cash. Difference is recorded and requires a reason or manager approval according to policy.

At configured closing time, show a reminder and lock new transactions after the configured grace/lock policy. Do not silently close a register or fabricate counted cash. An authorized manager can reopen a closed session with a reason and audit entry.

Historical reports may be viewed without opening a new register. This avoids blocking management from reviewing past business.

## 11. Data and reliability principles

- SQLite database stored in a protected application data directory, not beside the executable.
- Use parameterized SQL for all queries.
- Use transactions for checkout, purchase posting, register closing and stock movements.
- Use foreign keys and indexes.
- Use Decimal-style integer minor units or integer paisa/rupee rules for money; never rely on binary floating-point for totals.
- Store timestamps consistently and display local Pakistan time.
- Preserve sale-time product name, SKU and price snapshots in sale items.
- Use soft deletion for master data where historical records may refer to it.
- Keep audit records for sensitive actions.
- Use SQLite online backup API, integrity checks and restore confirmation.
- Keep GUI responsive by moving printing, backup compression and long report generation to background workers.

## 12. Security and licensing

- Passwords are stored as salted password hashes using a modern password-hashing library, never plaintext.
- Enforce permissions in service functions as well as hiding/disabling GUI controls.
- Activation uses a machine fingerprint and digitally signed license file. The private signing key stays with National Tech Forge and is never packaged in the app.
- Hardware fingerprinting is imperfect: Windows reinstallations or hardware changes can require reactivation. Provide a controlled reissue process.
- Packaging Python source as an executable is not tamper-proof. Activation is a deterrent and licensing control, not a guarantee against reverse engineering.
- Keep database, logs and backups under Windows application-data locations with appropriate file permissions.

## 13. Proposed technology

| Component | Technology |
|---|---|
| Language | Python 3.11+ for Windows 10/11 |
| UI | Tkinter / ttk; optional CustomTkinter only if it does not reduce compatibility |
| Database | SQLite |
| Images | Pillow |
| PDF reports | ReportLab |
| Excel | OpenPyXL |
| Windows printing | Win32 printing APIs / tested printer driver integration |
| Password hashing | Argon2id or bcrypt |
| License signature | Ed25519 via `cryptography` |
| Packaging | PyInstaller + installer |
| Tests | pytest |

Windows 7 is a legacy target and needs a separate, frozen dependency set and testing. Modern Python releases no longer support Windows 7. Do not promise Windows 7 compatibility until the chosen Python runtime, printer libraries and installer are tested on a real Windows 7 machine.

## 14. Success criteria

- A new cashier can complete a takeaway order after brief training.
- Product click updates cart and totals immediately.
- An occupied dine-in table recalls exactly one running order.
- Checkout creates one sale and its payment records atomically.
- Receipt and kitchen token print correctly on the selected printer.
- Closed register blocks unauthorized new operational transactions.
- Sales, purchases, credit and stock balances reconcile with their ledgers.
- Backup can be restored and passes database integrity check.
- Unauthorized machine cannot activate using a copied application folder alone.
- The application remains usable during normal busy-hour activity.

## 15. Delivery outputs

- Installable Windows application
- Source code
- SQLite schema and migration scripts
- Default admin setup flow
- User guide for cashier and manager
- Printer setup guide
- Backup/restore guide
- Activation administration guide
- Test checklist and release notes
