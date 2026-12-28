# ForgePOS — Minimum Viable Product (MVP)
**Purpose:** Define the first usable release and prevent scope creep.

> **Status — v1.0.0:** The MVP scope in this document is implemented and shipped.
> See the [README](../README.md) for the as-built feature list, Windows installer
> instructions, the demo video and test results.
>
> **Post-MVP enhancements shipped in v1.0.0:** made-to-order products (no stock
> tracking), quick Add Expense actions on Dashboard/POS/Purchases, dashboard chart cards
> and report chart panel, kitchen-slip printing with a styled preview dialog for saved
> open/dine-in orders, full-screen POS with big product tiles and a typed/tiled dine-in
> table picker, save-first dine-in flow (Print Kitchen Slip or New Order), a simple
> Cash / Online / Udhaar checkout popup with customer selection, and read-only customer
> and employee ledger views reachable from Customers and Users & Roles (inactive
> accounts included by default in the Udhaar lists).

## 1. MVP objective

Deliver a dependable single-computer Windows POS for a fast-food shop. The MVP must complete the full daily cycle: open register → take orders → print customer/kitchen slips → record sales → manage purchases and Udhaar → close register → view reports → back up data.

## 2. MVP release boundary

### Included in MVP

- Login, password hashing and role permissions
- Restaurant profile, logo, address, phone and receipt footer
- Product categories and products
- Takeaway, Delivery and Dine-in order types
- Takeaway selected by default
- Dine-in table selection and running order recall
- Delivery customer/address/phone/charges
- POS search, category filter, product buttons and cart
- Quantity increase/decrease, remove item, item note
- Discount by fixed amount or percentage with permission/limits
- Customer selection and Walk-in default
- Cash, card, bank/online and split tender
- Udhaar checkout only when user has permission and customer account is selected
- Checkout confirmation and unique invoice number
- Customer receipt and kitchen token printing (58mm/80mm)
- Last five completed orders per order type plus all active orders
- Sales list, date/type/payment filters, view and reprint
- Safe sale void/reversal workflow (not physical deletion)
- Purchases, supplier list, purchase history and supplier balance
- Basic stock items, stock in/out/adjustment and low-stock list
- Customer Udhaar and employee advance/repayment ledgers
- Register open, cash movements, closing count and variance
- Daily, date-range, item, payment, purchase, stock, Udhaar and register reports
- PDF and Excel export for key reports
- User/role/permission administration
- Daily automatic backup, manual backup and restore
- Machine-bound signed activation
- Audit log for critical actions
- Installer and desktop shortcut

### Not included in MVP

- Multi-PC live synchronization
- Cloud backup service (local folder backup is included)
- Online order acceptance
- QR table ordering
- Loyalty points and marketing
- Payroll
- Full double-entry accounting
- Automated recipe depletion until recipes are tested
- FBR integration
- Advanced kitchen display screen
- Multiple branches

## 3. MVP screens

1. Login
2. First-run setup wizard
3. Dashboard
4. Register opening dialog
5. POS
6. Table selector
7. Delivery details dialog
8. Customer picker / add customer
9. Payment dialog
10. Print selection dialog
11. Active orders / order recall
12. Sales list and sale details
13. Product/category management
14. Customer management
15. Supplier management
16. Purchase entry and history
17. Inventory list and stock adjustment
18. Udhaar accounts and ledger
19. Employee advances
20. Register closing and history
21. Reports
22. Users and roles
23. Restaurant / printer / register / backup settings
24. Activation status
25. Audit log

## 4. MVP acceptance criteria

### Login and setup
- First launch requires restaurant setup and creation of the first administrator.
- No default shared password is shipped.
- Inactive or unauthorized installation is blocked with a clear support message.
- User sees only permitted modules and actions.

### POS
- Takeaway is active when POS opens; POS uses the full window and hides the shell
  header/navigation until **Exit Full Screen** is pressed.
- Selecting Delivery asks for required delivery details.
- Selecting Dine-in opens the table picker (type a table number or click a table tile).
- Selecting an occupied table recalls its active order rather than creating another.
- Saving a dine-in order stores it first, then offers **Print Kitchen Slip** (styled
  preview dialog) or **New Order**; the order stays open until payment completes.
- Made-to-order products (for example pizzas) skip stock checks and stock deduction.
- Clicking a product adds it to cart; clicking again follows the configured quantity behavior.
- Cart totals update without a full-screen refresh.
- Checkout cannot proceed with an empty cart.
- Checkout requires an open register.
- The checkout popup offers Cash (received auto-filled with live change), Online and
  Udhaar (customer required); split payments remain available in the service layer.
- A completed checkout creates one sale, sale items and payment records in one database transaction.
- Repeated checkout clicks cannot create duplicate sales; use an idempotency token/order state lock.

### Printing
- Cashier can choose receipt, kitchen token, both or later.
- Saved open/dine-in orders can print a kitchen slip before payment (first print
  `pos.use`, reprint `sales.view`; cancelled orders rejected).
- Printer failure does not lose the sale.
- Failed jobs are visible and can be retried.
- Reprint is marked as COPY / REPRINT where appropriate.

### Register
- Register cannot be opened twice by the same terminal.
- Closing records expected and counted cash, variance and closing user.
- Closed register blocks new sales.
- Manager reopen requires permission, reason and audit log.

### Purchases and stock
- Purchase posting records supplier, lines, totals and payment.
- Stock changes only when a purchase is posted, not while a draft is being edited.
- Voiding a posted purchase reverses its stock and payable effect with an audit trail.
- Stock adjustment requires reason and permission.

### Udhaar
- Credit sale is associated with a customer.
- Payments reduce outstanding balance.
- Ledger shows dated debits, credits, reference and running balance.
- Customer/employee balances are derived from transactions, not manually overwritten.

### Backup
- Daily backup runs at configured time when app is running; if missed, it runs on next launch.
- Backup includes database and required configuration, excluding secrets that should not be copied.
- Restore is admin-only, requires confirmation and creates a pre-restore backup.
- Integrity check runs after restore.

## 5. Suggested MVP build order

| Phase | Build | Exit condition |
|---|---|---|
| 1 | Database, login, setup, permissions | Admin can sign in and configure restaurant |
| 2 | Products, categories, customers, tables | Master data works |
| 3 | POS order flow and cart | Takeaway, delivery and dine-in orders work |
| 4 | Checkout, payments and printing | Sale and slips work reliably |
| 5 | Sales and recall | History and order recovery work |
| 6 | Register | Opening/closing controls transactions |
| 7 | Purchases, suppliers and stock | Purchase and stock ledger reconcile |
| 8 | Udhaar and expenses | Customer/employee balances reconcile |
| 9 | Reports, backup and activation | Release operations complete |
| 10 | QA, installer and training | Acceptance checklist passes |

## 6. MVP test data

Create realistic sample data for testing only:
- Categories: Burgers, Shawarma, Fries, Platters, Appetizers, Drinks, Deals
- Products: Zinger Burger, Chicken Shawarma, Regular Fries, Loaded Fries, Chicken Platter, Cold Drink
- Tables: T01–T08
- Customers: Walk-in Customer and sample named customers
- Suppliers: Chicken supplier, bakery supplier, grocery supplier

All prices must be editable by the restaurant; sample prices must not be treated as actual menu prices.

## 7. Release definition

MVP is complete only when:
- All critical acceptance criteria pass.
- Database migration and backup/restore tests pass.
- Thermal printer tests pass on the restaurant's actual printer.
- Staff can complete a shift using the user guide.
- No known data-loss or duplicate-checkout defect remains.
