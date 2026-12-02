# PACER Collector UI

Django app for searching PACER, reading CM/ECF dockets, and downloading case documents. Sign in on the web form, or put credentials in a local `.env` file that is not committed.

## Setup

Python 3.10 or newer.

```bash
pip install -r requirements.txt
copy .env.example .env
```

Fill in `.env` only if you want credentials loaded from the environment. You can also leave it blank and sign in on the login page.

| Variable | Purpose |
|---|---|
| `PACER_USERNAME` | PACER login id |
| `PACER_PASSWORD` | PACER password |
| `PACER_CLIENT_CODE` | Optional billing client code |
| `PACER_OTP_CODE` | Only if the account uses MFA |
| `PCL_ENV` | `production` or `qa` |
| `PACER_CASES_ROOT` | Optional folder for case files. Default: `data/cases` |

CourtListener is optional. Enter its token on the login page, or turn it off in Settings.

```bash
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000/

## What you can do

- Search the PACER Case Locator and look up a case on CM/ECF.
- Open a case, read docket entries, estimate document cost, and download PDFs.
- Upload a CSV (`court_id`, `docket_str`) for a background bulk job.
- Browse inventory, receipts, and a case/lawyer graph.
- Track an MDL: discover member cases, choose documents, and export CSV.

Each opened case is stored as:

```
{cases_root}/{court}_{docket}/
  case_summary.json
  docket_meta.json
  download/
```

## Layout

| Path | Role |
|---|---|
| `collector/` | Django views, models, templates, and services |
| `pacer_collector/` | CM/ECF fetch, documents, and billing |
| `pacer_clients/` | PACER login and PCL search clients |
| `config/` | Django settings and URL routes |
| `data/` | Local case files, graph store, and MDL samples |

## What is not in git

`.env` is ignored. The committed `db.sqlite3` is a snapshot with `django_session` removed, because those rows held the PACER password, the PACER session token, and the CourtListener token. Your copy on disk is unchanged. Do not commit it again after you sign in.
