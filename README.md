# ProcureFlow

A Django web app for purchase requests, two-stage approval, supplier quotation scoring, ordering,
delivery rating and a management dashboard. Built for ICT727 Capstone (KOI).

## Quick start

The default database is **SQLite**, so a fresh clone runs with no database server and no
configuration. In the project folder:

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_users
python manage.py seed_demo_data            # optional: demo requests for the dashboard
python manage.py runserver
```

Open http://127.0.0.1:8000/ and sign in with one of the accounts below.

### Running on MySQL / MariaDB instead (optional)

1. Uncomment `mysqlclient` in `requirements.txt` and install it.
2. Start **MySQL** in the XAMPP control panel. In phpMyAdmin create an empty database
   `procureflow` (collation `utf8mb4_unicode_ci`) and a user, or use `root` with no password
   locally.
3. Copy `.env.example` to `.env`, set `DB_ENGINE=mysql` and fill in the credentials. The
   same values can be set as environment variables instead:
   ```
   set DB_ENGINE=mysql
   set DB_NAME=procureflow
   set DB_USER=root
   set DB_PASSWORD=
   ```
4. Run `migrate`, `seed_users` and `runserver` as above.

Note: Django 6.x requires MariaDB 10.11+ or MySQL 8.0.11+. The MariaDB bundled with older
XAMPP builds (10.4) is refused at startup; check with `mysql --version` before switching.

## Deployment settings

Local development needs no configuration: `DEBUG` is on, a development-only `SECRET_KEY`
is used and `ALLOWED_HOSTS` covers localhost.

For a real deployment set these in the environment (or `.env`):

| Variable | Notes |
|---|---|
| `DEBUG=0` | Turns on the HTTPS protections below |
| `SECRET_KEY` | Required when `DEBUG=0`; startup fails without it |
| `ALLOWED_HOSTS` | Required when `DEBUG=0`; comma-separated |

With `DEBUG=0` the app enables `SECURE_SSL_REDIRECT`, HSTS for one year, and secure
session and CSRF cookies. `python manage.py check --deploy` then reports no issues.

Generate a key with:

```
python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```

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
Runs against SQLite by default. On MySQL the database user needs CREATE privilege for the test database.

## Layout

- `core/workflow.py` approval, ordering and delivery rules (one place, used by the views)
- `core/analytics.py`, `core/reports.py` dashboard and CSV exports
- `core/views.py`, `core/forms.py`, `core/models.py`, `templates/`
- `core/management/commands/` `seed_users`, `seed_demo_data`
