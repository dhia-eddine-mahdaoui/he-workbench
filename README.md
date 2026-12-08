# HE Data Migration Workbench

Milestone 1 is a public report that Excel Desktop can connect to using Power Query. The report reproduces selected UK enrolment counts from HESA’s SB273 Figure 3 release.

## Run locally

Requires Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js with npm, and Docker Compose.

```sh
uv sync --locked
npm ci
npm run build
docker compose up -d --wait db
uv run manage.py migrate
uv run manage.py seed_workbench
uv run manage.py runserver 127.0.0.1:8000
```

Open [the report](http://127.0.0.1:8000/). If the default PostgreSQL port, 55473, is in use, export `WORKBENCH_DB_PORT` before running Docker Compose and Django. To point Excel on another computer at a reachable server, set `WORKBENCH_PUBLIC_BASE_URL` to that server’s origin before downloading the workbook. A production deployment requires its own database credentials, Django secret key, allowed hosts, HTTPS and static file serving.

## Verify the workbook in Excel Desktop

1. While the app is running, download the current workbook and open it in Excel Desktop. If prompted, enable external connections and choose Anonymous authentication.
2. Select **Data → Refresh All**. Wait for the Enrolments query to finish. On the **Report** sheet, confirm that **Loaded release** is `sb273-figure-3-extract-v1`.
3. Compare the three exact lookups and the separately published total with the report and HESA sources below.
4. Save, close, and reopen the workbook. Repeat the refresh and comparison. The **Data** sheet contains the single connected query table. Use the pinned workbook to refresh against the original release after the current feed changes.

| Academic year | Level of study | Published enrolments |
| --- | --- | ---: |
| 2024/25 | First degree | 1,920,660 |
| 2023/24 | First degree | 1,897,635 |
| 2024/25 | Postgraduate | 796,550 |
| 2024/25 | All levels of study (published total) | 2,863,180 |

The workbook includes cached data. A workbook that opens and displays the right figures still needs a successful **Refresh All** to establish that its connection works. Automated tests verify the feed and workbook package. The Excel Desktop close/reopen acceptance check requires Excel Desktop.

## Data and feeds

The seed uses eight rounded, unsuppressed counts transcribed from the [Figure 3 metadata](https://www.hesa.ac.uk/data-and-analysis/sb273/figure-3), the [SB273 numbers bulletin](https://www.hesa.ac.uk/news/27-01-2026/sb273-higher-education-student-statistics/numbers), and the [HESA release summary](https://www.hesa.ac.uk/news/27-01-2026/uk-he-student-numbers-fall-second-year-in-a-row). Source credit goes to HESA (part of Jisc), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). HESA’s raw Figure 3 CSV returned HTTP 403 during implementation. The manifest records the SHA-256 of the bundled transcription and a separate SHA-256 of the normalized export.

The current CSV is revalidatable. The pinned CSV always addresses one release ID. Each returns the complete eight-row demo export, with a single release ID across its rows. Both are available from the report, along with the manifest and a portable Power Query script.

Run the PostgreSQL-backed checks with `uv run pytest` after starting the database and running `npm ci`.
