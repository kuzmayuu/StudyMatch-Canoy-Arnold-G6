# StudyMatch: Account Feature (Phase 1)

Full-stack Django project (Django templates for the frontend) using PostgreSQL or Supabase (PostgreSQL). SQLite is not used.

## 1. Setup

1. **Python 3.10+** and PostgreSQL (or a Supabase project).
2. Create and activate a virtual environment, then install packages:

   ```bash
   python -m venv venv
   venv\Scripts\activate          # Windows   (macOS/Linux: source venv/bin/activate)
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill in your values.
   - **Local PostgreSQL:** create an empty database first (`CREATE DATABASE studymatch;`), then set `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`.
   - **Supabase:** copy the connection string from *Project Settings > Database*, and set it as `DATABASE_URL` (keep `?sslmode=require`).
   - `ALLOWED_EMAIL_DOMAIN=cit.edu` limits registration to CIT-U emails (BR-01). Change it if your school email domain differs, or leave it empty while testing.
4. Create the tables. The `accounts` migration is generated from the models:

   ```bash
   python manage.py makemigrations accounts
   python manage.py migrate
   ```
5. Create an **administrator** (admins are created here, never through public registration):

   ```bash
   python manage.py createsuperuser
   ```
6. Run the server and open http://127.0.0.1:8000/

   ```bash
   python manage.py runserver
   ```

Run the automated tests with `python manage.py test accounts` (Django creates a temporary test database, so your PostgreSQL user needs permission to create databases; on Supabase, run tests against a local PostgreSQL instead).

## 2. How each requirement is met

| Requirement | Where |
|---|---|
| Registration form with validation (required fields, valid email, unique email and student ID, matching passwords), success and error messages | `accounts/forms.py` (`RegistrationForm`), `views.register_view`, `templates/accounts/register.html` |
| Passwords hashed with Django's built-in authentication | Custom user model with `set_password()` (PBKDF2); never stored as plain text |
| Login with clear error on invalid credentials, logout ends the session | `LoginForm`, `login_view`, `logout_view` (POST only) |
| Protected pages | `@login_required` and `@role_required` in `accounts/decorators.py`; logged-out users are sent to the login page |
| Two roles with separate dashboards | `User.role` = `STUDENT` or `ADMIN`. After login each user goes to `/dashboard/student/` or `/dashboard/admin/` |
| Cannot open another role's dashboard by URL | `role_required` returns a 403 "Access denied" page |
| View and edit own profile | `/profile/` and `/profile/edit/`; there is no user id in the URL, so users only ever see their own |

## 3. Business rules from the SDD implemented in this phase

BR-01 (CIT-U email domain), BR-02 (unique student ID and email), BR-03 (password with letter and number, hashed), BR-04 (account locks for 15 minutes after 5 failed logins), BR-05 (suspended accounts cannot log in), BR-06 (users edit only their own profile), BR-32 (only an administrator can suspend or restore accounts; shown on the admin dashboard).

## 4. Project structure

```
studymatch/        project settings and root URLs
accounts/          models (User, Profile), forms, views, urls, decorators, validators, admin, tests
templates/         base.html and accounts/*.html (Django templates)
static/css/        style.css
```

## 5. Notes

- The `users` and `profiles` tables follow the data dictionary in the SDD (the password hash is stored in Django's `password` column).
- Uploaded profile photos are saved to `media/` (served by Django only while `DEBUG=True`).
- The "Find partners / Groups / Sessions" cards on the student dashboard are placeholders for the next phases.


## 6. Core feature: Study Partner Matching (`matching` app)

This is what StudyMatch exists to do: help a student find compatible study partners and connect with them. It is a vertical slice through the database, backend and Django templates.

**Student flow**

1. **My subjects** (`/matching/my-subjects/`): choose up to 10 subjects from the catalog.
2. **Availability** (`/matching/availability/`): add, edit and delete weekly time slots.
3. **Preferences** (`/matching/preferences/`): study style, group size and venue (optional, improves ranking).
4. **Find partners** (`/matching/partners/find/`): see compatible students ranked by a match score from 0 to 100, optionally filtered by subject.
5. **Send a request** to a partner for a shared subject, with an optional message.
6. **Requests** (`/matching/requests/`): accept or decline requests you received; cancel pending requests you sent; remove finished ones from your history. Pending requests expire after 7 days.
7. **Partners** (`/matching/partners/`): your accepted partners. Their email is only shown after a request was accepted.

**Administrator flow**: manage the subject catalog (`/matching/subjects/`: add, edit, delete) and see the overview of the matching activity on the admin dashboard. It also lists every match request (read only).

**Tables (from the SDD ERD)**: `matching_subject`, `matching_usersubject` (many-to-many link between users and subjects), `matching_availabilityslot`, `matching_studypreference`, `matching_matchrequest`. Each record belongs to a user through a foreign key, and students can only see or change their own records.

**CRUD**: Subjects (admin create/read/update/delete), my subjects (add/list/remove), availability slots (create/read/update/delete), study preferences (create/update), match requests (send, view, accept/decline/cancel, delete from history).

**Business rules enforced**: BR-07 (1 to 10 subjects, no duplicates), BR-08 (subject and slot needed before matching), BR-09 (slot must end after it starts and not overlap), BR-10 (one preference record per student), BR-11 to BR-17 (candidate rules, match score, no self or duplicate requests, 20 pending request limit, only the receiver responds, 7-day expiry, email shown only after acceptance).

## 7. Hardening (PD3)

No new features were added in this increment. The existing features were made harder to break.

| Area | What was done |
|---|---|
| Validation and errors | Every form is validated on the server (required fields, formats, ranges, business rules BR-01 to BR-16). Every action shows a success or error message. Custom 400, 403, 403 (CSRF), 404 and 500 pages replace Django's debug pages. Unknown ids return 404 through `get_object_or_404`. |
| Access control | Every view requires login and checks the role inside the view (`role_required`). Records are always looked up with the logged-in user (for example `get_object_or_404(AvailabilitySlot, pk=pk, user=request.user)`), so changing an id in the URL gives a 404. A suspended user's existing session stops working immediately. |
| Safe requests | All data-changing views accept POST only. Delete actions show a confirmation page first (GET shows the question, POST deletes). Every POST form has a CSRF token. No raw SQL and no `\|safe` is used. |
| Secrets and DEBUG | `SECRET_KEY`, database credentials and `DEBUG` come from `.env`. `DEBUG` is off unless `.env` turns it on, and the site refuses to start without a `SECRET_KEY`. |
| Data integrity | Constraints: unique (email, student ID, case-insensitive subject code, one pending request per pair and subject), check (end time after start, no self requests, score 0 to 100), choices and validators (photo type, year level, group size). Multi-step saves use `transaction.atomic()` and request answers lock the row with `select_for_update()` so a double click cannot answer twice. Forms redirect after a successful POST, and buttons lock after the first click. |
| Foreign keys (`on_delete`) | `CASCADE` for records that belong to a user (profile, subjects, slots, preferences, requests), because they have no meaning without the user. `PROTECT` for `MatchRequest.subject`, so a subject used in requests cannot be deleted (mark it inactive instead). |
| Performance | `select_related` and `prefetch_related` are used on list pages (requests, partners, candidates, subjects). |
| Files | Profile photos must be jpg, jpeg, png, gif or webp, at most 2 MB. Replaced photos are deleted from disk. |

### Running the tests

```
python manage.py test
```


## 8. Deployment

**Live website:** https://studymatch-14il.onrender.com

**GitHub repository:** https://github.com/kuzmayuu/StudyMatch-Canoy-Arnold-G6

### Test accounts

These are demo accounts for testing the deployed application only.

| Role | Email | Test password |
|---|---|---|
| Administrator | `admin@cit.edu` | `StudyMatch2026` |
| Student | `student@cit.edu` | `StudyMatch2026` |

Do not use these credentials for personal accounts or other services.

### Deployment steps followed

1. Push the StudyMatch project to the GitHub repository.
2. Create and configure the Supabase PostgreSQL database.
3. Copy the Supabase database connection string and configure it in Render as `DATABASE_URL`, including `?sslmode=require`.
4. Create a Render web service and connect it to the GitHub repository.
5. Configure the production environment variables in Render, including `SECRET_KEY`, `DATABASE_URL`, and `DEBUG` with debugging disabled.
6. Configure the service to install the project requirements and run the Django application with Gunicorn.
7. Run the Django database migrations against the Supabase database.
8. Collect the static files for production.
9. Run the demo-data seed command to create the administrator and sample student accounts.
10. Deploy the service on Render and use `/login/` as the health-check path.
11. Open the live website and test the student and administrator accounts and their role-specific pages.

The Render deployment configuration handles package installation, static-file collection, migrations, and demo-data seeding. The application uses Supabase PostgreSQL for its production database.

### Live deployment notes

- The application is hosted on Render using a free web service.
- PostgreSQL is hosted by Supabase.
- The application runs with Django and Gunicorn, and static files are served using WhiteNoise.
- The free Render service may sleep when idle, so the first request after inactivity may take longer to load.
- Profile photos are stored on the web server's local disk and may not persist across free-tier redeployments.
