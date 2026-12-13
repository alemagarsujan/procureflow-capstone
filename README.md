# ProcureFlow

A Django web app for purchase requests, two-stage approval, supplier quotation scoring, ordering,
delivery rating and a management dashboard. Built for ICT727 Capstone (KOI).

## Quick start (Windows + XAMPP MySQL)

1. Start **MySQL** in the XAMPP control panel. In phpMyAdmin create an empty database `procureflow`
   (collation `utf8mb4_unicode_ci`) and a user, or use `root` with no password locally.
2. In the project folder:
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Set the database details (defaults in `procureflow_site/settings.py`: name `procureflow`, user `procureflow`,
   host `127.0.0.1`, port `3306`). Override with environment variables, for example:
   ```
   set DB_NAME=procureflow
   set DB_USER=root
   set DB_PASSWORD=
   ```
   To use the old SQLite file instead, run `set DB_ENGINE=sqlite`.
4. Create tables and test data:
   ```
   python manage.py migrate
   python manage.py seed_users
   python manage.py seed_demo_data            # optional: ~500 demo requests for the dashboard
   python manage.py runserver
   ```
5. Open http://127.0.0.1:8000/ and sign in.

## Test accounts (password `Pass1234!`)

| Username | Person | Role |
|---|---|---|
| requester_test | Sam Lee | Requester |
| manager_test | Sujan Ale Magar | Line Manager |
| procurement_test | Alex Taylor | Procurement |
| finance_test | Priya Nair | Finance / Exec |
| admin_test | Admin | Admin |

## Business rules enforced by the code

- Request **over $5,000**: Line Manager approves first, then Finance. **$5,000 or less**: Line Manager only.
- You cannot approve your own request. The wrong role, or the same person at two stages, is refused.
- Rejecting or returning needs a comment. Returned requests are resubmitted by the requester and start a new approval round.
- A supplier can only be ordered when the request is **Approved** and has **2 or more quotations**.
- Choosing a quotation that is not the top weighted score (cost 40, delivery 30, quality 20, service 10) needs a written reason.
- Procurement confirms delivery and rates the supplier (delivery 30, quality 30, price 20, responsiveness 20, shown /100). This completes the request.
- Every decision, order and delivery is written to the audit log with the user, role and time.

## Demo script (UC1: laptops, $7,800)

1. `requester_test`: New request, $7,800, submit.
2. `manager_test`: Approval queue, open request, Approve (it now waits for Finance).
3. `finance_test`: Approval queue, Approve.
4. `procurement_test`: Quotations, pick the request, add two quotations, confirm the top supplier.
5. `procurement_test`: open the request, Confirm delivery with ratings, status becomes Completed.
6. `admin_test`: Audit log shows each step. Any approver: Dashboard shows the spend and turnaround.

## Tests

```
python manage.py test tests
```
(`set DB_ENGINE=sqlite` first if MySQL is not running; MySQL users need CREATE privilege for the test database.)

## Layout

- `core/workflow.py` approval, ordering and delivery rules (one place, used by the views)
- `core/analytics.py`, `core/reports.py` dashboard and CSV exports
- `core/views.py`, `core/forms.py`, `core/models.py`, `templates/`
- `core/management/commands/` `seed_users`, `seed_demo_data`
