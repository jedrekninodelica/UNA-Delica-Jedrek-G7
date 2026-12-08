# UNA

UNA is a web-based workload tracking and analytics system for college students and instructors.
Instructors post course deadlines, and students rate how approachable each task feels.
UNA ranks the tasks and shows the single task to start now on a "Focus One" screen.

Built with full-stack Django (Django templates) and PostgreSQL hosted on Supabase.
This project started from the CampusConnect class activity and was extended for UNA.

## Project Development 1: Account Feature

- **Sign up** with required fields, a valid and unique email, a unique username, and a matching password confirmation. Passwords are hashed by Django.
- **Log in and log out.** Wrong credentials show an error. Logging out ends the session.
- **Protected pages** use `LoginRequiredMixin`. Logged-out users are sent to the login page.
- **Two roles: Student and Instructor.** After login, each user goes to their own dashboard. Opening the other role's dashboard shows an "Access denied" page (403).
- **Profile.** Users view and edit their own name, email, course/program, contact number, and profile photo, and can change their password. The profile URLs have no user ID, so users can only reach their own profile.

## Project Development 2: Core Feature (Focus One)

UNA's core feature takes a deadline from the instructor all the way to the one task a student should start now.

1. **Instructor** adds a course, creates a section, and gets an 8-character join code.
2. **Student** joins the section with the join code.
3. **Instructor** posts a deadline (assignment, quiz, project, or exam) in the section.
4. **Student** adds the deadline to their tasks, or creates a personal task, and rates how hard it is to start: 1 (very easy) to 5 (very hard).
5. **UNA** gives every open task a priority score and shows only the top one on the **Focus One** page.
6. **Student** starts it, skips it, or marks it done. Every action is saved in a task event log.

### Priority score

```
score = 0.7 x urgency + 0.3 x ease
urgency = 100 / (1 + days until due)     (an overdue task counts as 0 days)
ease = (6 - rating) x 10
```

Closer due dates and easier tasks come first. If two tasks have the same score, the one due earlier comes first.

### What each role can do

| | Student | Instructor |
|---|---|---|
| Courses and sections | Join with a join code, see joined sections | Add courses; create, edit, archive, restore, and delete their own sections |
| Deadlines | See deadlines from joined sections, add them to tasks | Post, edit, and delete deadlines in their own sections |
| Tasks | Create, edit, delete, rate, start, complete, and reopen their own tasks | No access (only students have tasks) |
| Focus One | Start, skip, or complete the top task | No access |

### Main rules

- A section with students cannot be deleted. It can only be archived, and an archived section accepts no new students or deadlines.
- A student can join a section and add a deadline to their tasks only once.
- Due dates must be in the future. The rating must be 1 to 5.
- When an instructor changes a due date, the unfinished tasks linked to it get the new date and a new score.
- Users only reach their own sections, deadlines, and tasks. Another user's record gives "not found" (404), and the wrong role gets "Access denied" (403).
- The most important rules are also database constraints, so the database refuses bad data even without the forms.

### Database tables

`courses`, `sections`, `enrollments`, `deadlines`, `tasks`, and `task_events`, linked with foreign keys as in the ERD.
Students and sections are many-to-many through `enrollments`.

## Project Development 3: Hardening

- **Custom error pages:** Styled `403.html`, `404.html`, and standalone `500.html` pages when `DEBUG=False`.
- **Validation and error handling:** Server-side validation with clear error banners on every form, safe handling of `IntegrityError` and `ProtectedError`, and completed tasks cannot be skipped on Focus One.
- **Data integrity:** Multi-step saves (deadline due-date sync, task creation with event logging, and task status changes) are wrapped in `transaction.atomic()`.
- **Query optimization:** `select_related` is used on list and dashboard views to avoid N+1 queries.
- **Automated tests:** Over 100 Django tests covering accounts, CRUD, validation, role/ownership access control, error pages, POST-only endpoints, and atomic rollbacks.

## Project Development 4: Deployment

- **Live Deployment:** https://una-reminders.onrender.com
- **Hosting:** Render (Web Service deployed from `main`, Singapore region)
- **Database:** PostgreSQL hosted on Supabase (Session pooler)

> Note: Render's free tier sleeps after inactivity, so the first page load may take 30–50 seconds.

### Test Accounts

| Role | Username | Password |
|---|---|---|
| Student | `student1` | `jeddelica123` |
| Instructor | `instructor1` | `jeddelica123` |

### Deployment Steps

1. Added `gunicorn` (production WSGI server) and `whitenoise` (static file serving when `DEBUG=False`) to `requirements.txt`.
2. Updated `una/settings.py` with `WhiteNoiseMiddleware`, `CompressedStaticFilesStorage`, `CSRF_TRUSTED_ORIGINS`, and `SECURE_PROXY_SSL_HEADER`.
3. Added `build.sh` to install dependencies, run `python manage.py collectstatic --no-input`, and apply database migrations (`python manage.py migrate`).
4. Merged the deployment settings into `develop` and then into `main`.
5. Created a free Render Web Service connected to this GitHub repository on the `main` branch (Singapore region) with:
   - **Build Command:** `./build.sh`
   - **Start Command:** `gunicorn una.wsgi:application`
6. Set environment variables on Render: `PYTHON_VERSION=3.13.7`, `DEBUG=False`, `SECRET_KEY`, `DATABASE_URL` (Supabase Session pooler URI), `DB_SSL_REQUIRE=True`, `ALLOWED_HOSTS=una-reminders.onrender.com`, and `CSRF_TRUSTED_ORIGINS=https://una-reminders.onrender.com`.
7. Verified the live HTTPS site in an incognito window: static files/CSS, custom 404 page, login, and the Focus One workflow.

## Setup

1. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   # Windows
   .venv\Scripts\activate
   # macOS / Linux
   source .venv/bin/activate
   ```
2. Install the requirements:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill it in.
   - `SECRET_KEY`: any long random string.
   - `DATABASE_URL`: in Supabase, click **Connect** and copy the **Session pooler** URI. Put in your database password.
4. Create the tables and an admin account:
   ```bash
   python manage.py migrate
   python manage.py createsuperuser
   ```
5. Run the server and open http://127.0.0.1:8000
   ```bash
   python manage.py runserver
   ```

## Tests

Run the full automated test suite (accounts, core feature, and hardening tests):

```bash
python manage.py test --keepdb
```

Or run without `--keepdb` on a fresh database:

```bash
python manage.py test
```

`--keepdb` reuses the test database on Supabase, so Django does not fail trying to drop it while pooled connections are open.

## Main URLs

| URL | Page |
|---|---|
| `/accounts/signup/` | Sign up |
| `/accounts/login/` | Log in |
| `/` | Sends you to your role's dashboard |
| `/student/` | Student dashboard (students only) |
| `/instructor/` | Instructor dashboard (instructors only) |
| `/accounts/profile/` | View your profile |
| `/accounts/profile/edit/` | Edit your profile |
| `/accounts/password/change/` | Change your password |
| `/student/focus/` | Focus One: the task to start now (students) |
| `/student/tasks/` | My tasks (students) |
| `/student/deadlines/` | Deadlines from my sections (students) |
| `/student/sections/` | Join a section, see joined sections (students) |
| `/instructor/sections/` | My sections and join codes (instructors) |
| `/instructor/deadlines/` | Deadlines in my sections (instructors) |
| `/admin/` | Django admin (superusers only) |
