# ForgePOS — UI/UX Design Document
**Design direction:** Familiar traditional Windows business software used in Pakistan  
**Audience:** Cashiers, shop owners, managers and kitchen staff, including first-time computer users.

## 1. Design philosophy

The application should feel like reliable desktop software, not a flashy website. Many Pakistani shops are familiar with older billing, inventory and accounting programs: fixed navigation, clear headings, compact tables, labelled buttons, visible totals and straightforward dialogs.

Use a practical Windows 7/10-era visual language while keeping modern font rendering and accessibility.

Principles:
1. Familiar before fashionable.
2. Every button has a clear text label.
3. Important information stays visible.
4. Use compact spacing without making text tiny.
5. Prefer tables and forms over decorative cards.
6. Use confirmation for financial/destructive actions.
7. Keep POS actions reachable by mouse and keyboard.
8. No hidden gestures, hover-only actions or icon-only navigation.

## 2. Visual style

### Window
- Main window maximized by default; minimum supported size 1280×720.
- Resizable, with sensible minimum dimensions.
- Traditional title bar and standard Windows controls.
- Avoid full-screen kiosk mode unless enabled by owner.

### Colors
| Use | Color |
|---|---|
| Main background | `#E9EDF2` |
| Workspace | `#FFFFFF` |
| Sidebar | `#263746` |
| Sidebar selected | `#DCEAF5` |
| Primary action | `#176B45` |
| Secondary action | `#315B78` |
| Border | `#B8C2CC` |
| Main text | `#202830` |
| Muted text | `#5D6872` |
| Warning | `#F2C14E` |
| Error/cancel | `#B43B35` |
| Available table | `#DDEFE3` |
| Occupied table | `#F8E4D7` |

Use color with text labels; never communicate status by color alone.

### Typography
- Default: Segoe UI, 10–11 pt.
- Headings: Segoe UI Semibold, 12–16 pt.
- POS product names: 10–12 pt.
- Grand total: 18–22 pt bold.
- Receipt: printer-appropriate monospaced font.
- Do not use decorative display fonts.

### Controls
- Standard ttk buttons, entries, comboboxes, treeviews and notebook tabs.
- Button height target 34–42 px.
- POS order type buttons larger: 48–58 px.
- Inputs have visible labels above or beside them.
- Required fields marked with `*` and explained.
- Numeric fields right-aligned.
- Currency shown as `Rs.` consistently.
- Use `+` and `−` buttons with text/accessible labels.

## 3. Main window structure

### Header
Left:
- Restaurant logo (small)
- Restaurant name

Right:
- Register status: OPEN / CLOSED
- Current cashier
- Date and time
- Logout

### Sidebar
Fixed width approximately 190–210 px.
Items:
1. Dashboard
2. POS
3. Sales
4. Purchases
5. Inventory
6. Udhaar
7. Customers
8. Reports
9. Users & Roles
10. Settings

Show text labels and simple familiar icons if available. Selected module uses a light background and dark text. Sidebar remains consistent on all screens.

### Main workspace
- Page title at top-left.
- Short helper text under title when needed.
- Content uses white panels with thin grey borders.
- Tables have visible column headings and alternating row backgrounds.
- Bottom status bar can show database status, version and last backup.

## 4. POS screen design

### Three-column layout
- Left order type rail: 150–175 px.
- Center product area: flexible.
- Right cart: 320–360 px.
- Top header height: 52–62 px.

### Order type rail
Three large stacked buttons:
- TAKEAWAY
- DELIVERY
- DINE-IN

Takeaway selected by default. Each button has text and optional simple icon. Do not use ambiguous icons alone.

Below buttons:
- OPEN ORDERS
- LAST ORDERS

### Product area
Top row:
- Product search entry with placeholder “Search product name or code...”
- Category tabs or a category list.
- Optional “All” category.

Products shown in a compact grid of rectangular buttons/cards. Each shows product name and price. Images are optional and disabled by default on low-spec PCs. Clicking a product adds it to the cart and gives a brief status confirmation.

### Cart panel
Header:
- Current order number / “New Order”
- Customer selector showing “Walk-in Customer”
- Add Customer button

Lines:
- Product name
- Unit price
- Quantity controls
- Line total
- Remove

Summary at bottom:
- Subtotal
- Discount (button opens small dialog)
- Delivery charges (only delivery)
- Tax (only if enabled)
- Grand Total
- Payment / CHECKOUT button

The cart should remain visible at all times in POS. If there are many lines, only the cart list scrolls; totals and checkout remain pinned at bottom.

### POS popups
Table selector:
- Window title “Select Table”
- Table buttons in simple grid.
- Each table displays code and status text.
- Available tables can be selected.
- Occupied table opens its current order after confirmation/info.
- Cancel button.

Delivery details:
- Customer name, phone, address, delivery charge, note.
- Search existing customer.
- Save and Continue / Cancel.

Payment:
- Large total at top.
- Method buttons or radio options.
- Amount entry.
- Split payment rows.
- Credit option only when permitted and customer selected.
- Complete Payment / Back.

Print:
- Customer Receipt
- Kitchen Token
- Both
- Print Later
- Close

## 5. Order recall screen/dialog

Use a tabbed window:
- Active Orders
- Takeaway
- Delivery
- Dine-in
- Recent Completed

Table columns:
- Order No.
- Time
- Type
- Table / Customer
- Items
- Total
- Status

Buttons at bottom:
- Open
- Add Items
- Print Token
- Settle Bill
- Cancel Order

Double-click row may open order, but visible Open button must also exist.

## 6. Sales screen

Top filter row:
- From date
- To date
- Order type
- Payment
- Search invoice/customer
- Search button
- Reset button

Main Treeview columns:
- Invoice
- Date/Time
- Type
- Customer/Table
- Cashier
- Total
- Payment
- Status

Bottom:
- Selected sale details
- View
- Print Receipt
- Reprint Kitchen
- Export
- Void / Reverse (permission controlled)

Never label a destructive action “Delete” if it actually creates a reversal. Use “Void Sale” and explain the effect.

## 7. Purchases and inventory

Purchase entry should resemble a traditional invoice form:
- Supplier and invoice reference at top.
- Date.
- Item grid in center.
- Add Item / Remove Item.
- Subtotal, discount, total.
- Paid and balance.
- Save Draft / Post Purchase / Print.

Inventory screen:
- Search item.
- Category filter.
- Stock list with item, unit, available quantity, reorder level and status.
- Buttons: Add Item, Stock In, Stock Out, Adjustment, Ledger.
- Adjustment asks for reason and permission.

## 8. Udhaar screen

Top tabs:
- Customers
- Employees

List columns:
- Name
- Phone/Employee code
- Total Credit
- Paid
- Balance

Detail ledger:
- Date
- Description
- Reference
- Debit
- Credit
- Balance

Actions:
- New Credit
- Receive Payment
- New Advance (employee)
- Receive Repayment
- Print Ledger

Use familiar words “Udhaar”, “Jama”, “Wasool” only if the restaurant prefers them; provide clear English labels alongside where useful.

## 9. Reports screen

Left report list and right filter/preview area, or a simple report selector at top.
- Report name
- Date range
- Filters
- Generate
- Print
- PDF
- Excel

Preview should show report title, restaurant name, selected date range, generated time and totals. Do not show charts by default; tables are more familiar and print better. Optional summary chart can be added later.

## 10. Register dialogs

Opening:
- Register number/terminal
- Cashier
- Opening cash
- Open Register

Closing:
- Opening cash
- Cash sales
- Cash refunds
- Cash expenses/purchases
- Udhaar collections
- Cash in/out
- Expected cash
- Actual counted cash entry
- Difference
- Reason
- Close Register

Use a large highlighted expected cash figure and a clear variance message. Do not automatically close without counted cash.

## 11. Settings

Use left-side settings categories with a simple form on the right:
- Restaurant Profile
- POS
- Receipt & Printer
- Tables
- Register
- Backup
- Security
- Activation
- About

Use Save Settings and Cancel buttons at the bottom. Warn before changing printer or register rules.

## 12. Accessibility and usability

- Minimum text size 10 pt; avoid tiny labels.
- Strong contrast.
- Keyboard tab order follows visual order.
- Focus outline visible.
- Enter and Esc behavior consistent.
- Do not rely on hover.
- Error messages state what happened and how to fix it.
- Confirmation dialog names the actual action and record.
- Use plain language: “No open register. Open the register before creating a sale.”
- Avoid jargon like “transactional entity” in the UI.
- Provide a simple first-run sample/demo mode clearly labelled DEMO.

## 13. Low-spec computer performance

- Avoid large product images by default.
- Use paginated Treeview lists.
- Load only the visible page of sales/purchases.
- Add database indexes for common search/filter fields.
- Cache product/category data and refresh after edits.
- Use background worker for PDF, Excel, backup and printing.
- Keep SQLite writes short and transactional.
- Avoid network calls and startup internet checks.
- Use a single local database on the computer.

## 14. Receipt design

### Customer slip (Thermal Invoice Design)
80 mm thermal roll, auto height, 72 mm printable width, black on white only, zero page
margin, dashed dividers. Font stack in the web reference is `"Segoe UI", Arial,
sans-serif`; thermal printers use their built-in monospaced font and GDI printing uses
fixed-width 12/13/15 px-equivalent body/strong/title weights to keep columns aligned.

```
          {business_name}
       {address_line_1, city}
         {phone_1}, {phone_2}
               {status}
Token# {token}            {order_type}
--------------------------------------
Order ID {order_id}   Date: {created_at}
Invoice#: {invoice_no}    User: {user}
Order Type: {order_type}
--------------------------------------
             Order Detail
Item                  Qty  Rate  Total
{item_name}           {q}  {r}   {t}
--------------------------------------
Sub Total                  {subtotal} Rs
GRAND TOTAL             {grand_total} Rs
Payment Mode : {mode}      {received} Rs
Change Due                   {change} Rs
Paid At: [{paid_at}]
Paid By: {paid_by}
--------------------------------------
           Customer Detail
{customer_name}
Order-Taker: {order_taker}   Printed: {printed_at}
--------------------------------------
    For any Complaint & Suggestions
    Please Contact us @ {complaint_phone}
--------------------------------------
 Software Developed by National Tech Forge
                Visit us on
  https://nationaltechforge.netlify.app/
```

- Item names wrap; Qty, Rate and Total stay right aligned without wrapping and use
  thousands separators (Rate/Total without a currency prefix; totals rows append `Rs`).
- Status is `Paid` only after payment is recorded (with nothing due); otherwise
  `Unpaid`. Unpaid orders hide Payment Mode, Change Due, Paid At and Paid By.
- Default customer name is `Walk-In`. Date is `dd/mm/yy hh:mm am/pm`; Paid At is
  `dd-mm-yyyy hh:mm:ss am/pm`. Reprints keep original order/paid times and refresh only
  the Printed time.
- The footer is fixed developer attribution; custom receipt footer text was removed.

### Kitchen slip
RESTAURANT NAME
KITCHEN TOKEN
Order number
Time | TAKEAWAY / DELIVERY / TABLE
--------------------------------
QTY   ITEM
      MODIFIERS / NOTES
...
--------------------------------
No customer payment details by default.

## 15. Branding

- App name: ForgePOS
- Developer: National Tech Forge
- Footer: “Developed by National Tech Forge | Copyright © 2026 National Tech Forge. All Rights Reserved.”
- Use restaurant logo/name as the primary identity; NTF attribution stays discreet in About, login footer and receipt footer.
- Do not make the NTF branding larger than the restaurant's own branding.

## 16. Design acceptance checklist

- A first-time cashier can identify POS and order types immediately.
- Takeaway is clearly selected by default.
- Dine-in table picker is obvious.
- Occupied tables are visually and textually distinct.
- Cart and grand total are always visible.
- Checkout is a single clearly labelled primary action.
- Every dialog has Cancel/Close.
- Sales and purchase lists have readable headings and filters.
- Important buttons are text-labelled.
- Screens work at 1280×720 and 1366×768.
- No horizontal scrolling on core POS at target resolution.
