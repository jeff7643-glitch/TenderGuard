# TenderGuard Kenya

TenderGuard is a public procurement monitoring service for Kenya. This first release provides a real, database-backed workflow for approved CSV imports, staff review/publication, public tender browsing, AI-assisted price anomaly screening, documented benchmark checks, and private citizen report handling. It contains no seeded or fabricated procurement records.

## Current release boundary

- **Public:** only records explicitly published by authorized staff are returned by public pages and APIs.
- **Staff:** a role-aware staff workspace surfaces tender publication queues, local AI review signals, recent imports, private report workflow counts, and audit activity only to accounts with the relevant permissions. Existing import, publish, and report-review actions remain permission-checked and audited.
- **Citizen reports:** the submission form does not request identity or contact fields. Report descriptions are private to authorized staff and are not exposed by a public listing endpoint. A short-lived HMAC of the connection address is used in Redis for submission rate limits. This is not a protected whistleblower channel; hosting providers, reverse proxies, and network providers may process connection metadata.
- **Account access:** staff accounts use password-based Django authentication with lockouts after repeated failed attempts. Citizen accounts can sign in with a verified email address or E.164 phone number and password; public registration and password recovery remain paused until secure email/SMS verification and recovery services are configured.
- **Price checks and AI:** sourced benchmark comparisons are transparent arithmetic, not AI findings. A local Isolation Forest model screens only published tender prices from the past 12 months, and only compares matching item/specification/unit/currency groups with at least five records across three entities. It flags high-price outliers at least 25% above their group's median for human review. Signals are not evidence of fraud; place, timing, delivery, taxes, warranty, and record quality still matter. No procurement or citizen data is sent to an external AI service.
- **Data integration:** official PPRA/e-GP/IFMIS access is not arranged. Staff can import approved CSV exports while agreements and data-sharing authority are pursued. No live government or retailer feed is connected.
- **Not yet included:** citizen account registration/following, report status tracking, multilingual content, live source connectors, cartel detection, and automated procurement decisions.
- **Policies still required:** define report/data retention, staff account lifecycle, incident response, and encrypted database/storage backups with the responsible organization before public launch.

## Run locally

Requires Python 3.12+.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py setup_roles
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Sign in at `/staff/login/` with the superuser created above. Citizen sign-in is at `/citizens/login/`; registration at `/citizens/register/` remains paused until a secure verification and recovery provider is configured. Local development uses SQLite and an in-process cache; neither is appropriate for a multi-instance public deployment.

Create staff accounts from the Django admin and assign only the required group:

| Group | Access |
|---|---|
| Tender data importer | View tender records and import approved CSV files |
| Tender publisher | Review, edit, publish, and unpublish imported records |
| Citizen report reviewer | View and update citizen report workflow status |
| Audit viewer | Read tender/import/audit metadata |

Users must also be marked as staff before they can sign in to the staff workspace.

## Approved CSV imports

The empty header template is at [`data/tender-import-template.csv`](data/tender-import-template.csv). Files must be UTF-8 CSV, at most 5 MB and 10,000 rows. Dates use `YYYY-MM-DD`; currency is `KES`. References must be unique. Imports are atomic and logged. Imported records remain private until a publisher explicitly publishes them from the staff admin.

Headers:

```text
reference,entity,county,item,specification,category,supplier,unit,currency,unit_price,quantity,procurement_status,published_on,benchmark_price,benchmark_source,benchmark_observed_on,benchmark_region
```

Leave all benchmark fields blank when there is no benchmark. A benchmark price requires its source and observed date; those values are displayed next to any price comparison.

## Container deployment

The container stack uses PostgreSQL for application records and Redis for shared report rate limits. The web service binds to localhost and must sit behind a correctly configured HTTPS reverse proxy; do not expose port 8000 directly to the internet. Use encrypted persistent storage and backups.

1. Copy `.env.example` to `.env`. Generate a unique `DJANGO_SECRET_KEY` with `openssl rand -hex 48` and a separate `POSTGRES_PASSWORD` with `openssl rand -hex 32`; set the real host name and HTTPS origin. Keep `.env` out of source control.
2. Run migrations, create least-privilege groups and create the initial administrator:

   ```sh
   docker compose run --rm web python manage.py migrate
   docker compose run --rm web python manage.py setup_roles
   docker compose run --rm web python manage.py createsuperuser
   ```

3. Start the services: `docker compose up -d`.
4. Configure HTTPS termination, backups and restoration checks, host firewalling, monitoring, log retention, an incident process, and organization-approved privacy/retention policies before inviting the public. Configure the trusted proxy to overwrite `X-Forwarded-Proto` and `X-Real-IP`; never accept client-supplied values for those headers. Do not enable HSTS subdomains/preload until every affected domain is ready for HTTPS.

Production settings require `DJANGO_SECRET_KEY`, `REDIS_URL`, and HTTPS. Staff login is protected by account/IP lockouts after repeated failed attempts. PostgreSQL is selected with `DATABASE_URL`; local development defaults to SQLite.

## AI signal limitations

The anomaly model is unsupervised because there is no verified dataset of past overpricing findings to train a supervised classifier. It detects unusual prices relative to comparable published records; it does not understand tender documents, prove collusion, or determine whether a price is fair. Small or unmatched datasets produce no AI signal. Staff and auditors must review the source records and procurement context.

## Validation

```sh
.venv/bin/python manage.py check
.venv/bin/python manage.py test
node --check public/app.js
```

## Public branding assets

The public repository excludes the supplied coat-of-arms and flag image files until permission to redistribute them is confirmed. The interface uses an original text monogram and CSS-only colour treatment instead.
