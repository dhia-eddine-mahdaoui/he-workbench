# HE Data Migration Workbench

**Move a report. Prove the figures.**

[![Workbench checks](https://github.com/dhia-eddine-mahdaoui/he-workbench/actions/workflows/checks.yml/badge.svg)](https://github.com/dhia-eddine-mahdaoui/he-workbench/actions/workflows/checks.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB)
![Django 5.2](https://img.shields.io/badge/django-5.2-092E20)
![PostgreSQL 17](https://img.shields.io/badge/postgresql-17-4169E1)
![MCP](https://img.shields.io/badge/MCP-Claude%20Code%20%C2%B7%20Codex-6b4fbb)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

After moving a higher education report to a new platform, how do you know you can still trust its figures? The workbench imports the original export, reconciles it against separately published numbers, blocks publication when they disagree, and keeps a record of who approved what.

[![Seven figures reconcile, a typing error blocks publication, and Claude reviews a wrong-filter candidate through the Workbench MCP](docs/demo.gif)](docs/demo.mp4?raw=true)

**[Download the video with sound](docs/demo.mp4?raw=true)** (1080p, 77 seconds, 25 MB)

## What it does

| | |
| --- | --- |
| **Reconcile before the first release** | Every configured figure has to match the original report. One wrong figure blocks publication and names itself. |
| **Compare every later candidate** | Added, removed, changed and redefined rows become findings that a person reviews. |
| **Publish with a trail** | Release notes, publisher, comparison and export hashes are recorded. Roll back with a reason. |
| **Hand off to Excel and Power BI** | A migration package ships the snapshot, workbook, query, manifest and mapping. |
| **Let an assistant read the evidence** | Claude Code, Codex or another MCP client can explain findings. It cannot approve, publish or roll back. |

```mermaid
flowchart LR
    A[CSV export] --> B[Validate against<br>dataset contract]
    B --> C{Reconcile or compare}
    C -- mismatch --> D[Blocked or held<br>for review]
    C -- reviewed --> E[Publisher approves]
    E --> F[CSV · Excel · Power BI]
    D -. read-only evidence .-> G[AI assistant via MCP]
```

## A real example

Enrolments at Welsh higher education providers, taken from [StatsWales dataset 4d24e840](https://stats.gov.wales/en-GB/4d24e840-4587-4054-bceb-3dc91da10ff9/start) and checked against Table 1 of Medr's separately published [Sta/Medr/01/2026 bulletin](https://www.medr.cymru/en/News/sta-medr-01-2026-students-in-higher-education-2024-25/).

| Academic year | Level of study | Medr Table 1 |
| --- | --- | ---: |
| 2024/25 | All levels | 143,825 |
| 2024/25 | Undergraduate | 111,755 |
| 2024/25 | Postgraduate | 32,070 |
| 2023/24 | All levels | 150,680 |
| 2023/24 | Undergraduate | 111,320 |
| 2023/24 | Postgraduate | 39,360 |
| 2016/17 | All levels | 129,395 |

- All seven match the filtered export exactly.
- Typing 111,775 instead of 111,755 blocks publication.
- A full-time-only export of the same dataset validates, but every one of its 63 rows is held for review. For 2024/25, all levels, it reads 102,430 where the approved all-modes release reads 143,825.

[`reports/test_real_data.py`](reports/test_real_data.py) runs this whole story in the test suite. The unfiltered 44 MB download exceeds the 5 MB upload limit, so analysts upload a filtered export.

## Quick start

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

## Try the Wales migration

With the app running (see above), open two more terminals:

```sh
uv run manage.py configure_report reports/data/wales-enrolments-report.yaml
uv run manage.py createsuperuser
uv run manage.py work_imports
```

1. Sign in, open **Workspace reports**, and choose **New import** for the Wales report.
2. Upload `reports/data/statswales-wales-enrolments-by-level.csv`, pick the `enrolments-wales-providers-v1` contract, and map **Academic year**, **Level of study** and **Data values**.
3. Choose **Reconcile with original report** and enter the figures above. Change one to see publication blocked.
4. Correct it, then publish with release notes.
5. Import `reports/data/statswales-wales-enrolments-full-time.csv` and choose **Compare with current release**.

## Ask an assistant to review

Sign in, choose **AI & MCP** in the sidebar, and select **Configure MCP** for the report. The setup page shows the commands for Claude Code and Codex. Create a token for each client. Tokens expire in 30 days, work for one report, and inherit your current workspace permissions. Choose read-only access for review, or allow draft preparation if you are an analyst, reviewer, or publisher. Revoke a token on the same page.

Save the token in a private file outside the checkout, for example `~/.config/he-workbench/mcp.token`, and give the file owner-only permissions (`chmod 600`). Use the absolute checkout and token paths below. Set the URL to the port where you started Django.

```sh
codex mcp add he-workbench -- uv --directory /absolute/path/to/he-workbench run --locked python -m workbench.mcp_server --url http://127.0.0.1:8000 --token-file /absolute/path/to/mcp.token
claude mcp add --transport stdio --scope local he-workbench -- uv --directory /absolute/path/to/he-workbench run --locked python -m workbench.mcp_server --url http://127.0.0.1:8000 --token-file /absolute/path/to/mcp.token
```

Any MCP client with stdio support can use the same command and arguments. The bridge runs on the operator's machine and connects to Django over loopback or HTTPS. Try asking the assistant to list recent imports, find a comparison, and explain its blockers by finding ID. The `review_release` MCP prompt provides a starting point. Review work may include private comparison figures in your chosen client's context. Release approval, rollback, and withdrawal require a signed-in publisher in the Workbench.

For an optional **Generate AI review brief** action inside a comparison, set `WORKBENCH_REVIEW_AI_MODEL` to an OpenAI model with Structured Outputs support and `WORKBENCH_REVIEW_AI_API_KEY` on Django, then restart it. The workbench uses existing mapping AI credentials if no review-specific configuration is supplied. This action sends workflow status and aggregate finding counts to OpenAI. Using the MCP tools with your own assistant requires no separate OpenAI key on the Workbench server.

## More guides

<details>
<summary><b>Release workflow, roles and private storage</b></summary>

In a second terminal run `uv run manage.py work_imports` to process queued jobs. Create a local administrator with `uv run manage.py createsuperuser` and sign in from the report. Ordinary accounts use reader, analyst, reviewer or publisher memberships per organisation. The superuser is intended for local setup and administration.

1. Open **Imports**, upload a CSV, check its headers and sample rows, choose the dataset contract, and map the required fields. Record the source URL, publication identifier and methodology reference. These are copied into the candidate release's manifest. The bundled published extract is a usable sample. Save a mapping profile if you want to apply it later.
2. Queue validation and check the job. Row-level errors identify a source column. A corrected mapping creates a new job; resubmitting the same file and mapping returns the original job.
3. In **Comparisons**, record the original workflow and reconcile values from the same release. Enter the values manually or download the release-specific baseline CSV template and upload the completed figures. Reconciliation is blocked when a rebuilt figure uses a different level of study from the original, even if the totals match, unless you record why the two definitions are equivalent. A CSV comparison records the original file’s name and SHA-256. For an import candidate, use **Compare with current release** to inspect changes across releases.
4. Review the findings, publish an eligible candidate with release notes, and use **Releases** to roll back with a reason. Wagtail manages release note revisions at `/cms/`. The publication event retains the exact approved revision.
5. Download a migration package for an approved release. It includes the snapshot, folder-connected Excel workbook, query, manifest and mapping. Workspace packages also include recorded comparisons and the publication notes. The included readme describes the single folder path to change in Excel.

Run `uv run manage.py queue_demo_releases` to queue the compatible, changed-definition, and suppression examples. Each is labelled synthetic. Only the original public extract and these explicitly seeded synthetic releases are eligible for the anonymous feeds. Uploaded sources and approved private releases stay within the organisation. Use the Releases page to download private CSVs and refresh them from an approved folder.

Local sources are stored in `private-media/` outside static file serving. Set `WORKBENCH_PRIVATE_S3_BUCKET` and, where needed, `WORKBENCH_PRIVATE_S3_ENDPOINT` and `WORKBENCH_PRIVATE_S3_REGION` to use a private S3-compatible bucket. Use the runtime's AWS credential provider and share the storage configuration between the web app and worker.

A report can start empty and take its first release from the original export. Run `uv run manage.py configure_report reports/data/wales-enrolments-report.yaml` to create one. Import the export, then choose **Reconcile with original report** and upload the figures from the legacy report. A first release can be published only after a reconciliation that passes for every configured figure. Later releases use the release comparison.

</details>

<details>
<summary><b>Reuse across reports, Tableau metadata, Power BI, AI mapping and the API</b></summary>

Open **Workspace reports → New report** to create a private report using an existing report’s approved snapshot and figures. Use the row’s **New import** action to upload a CSV. To define custom metric filters and a starting snapshot, use `uv run manage.py configure_report reports/data/first-degree-report.yaml`. On a dependent report’s **Releases** page, choose an approved shared source release and select **Queue source snapshot**. The worker validates it independently, and the manifest records its upstream release and export hash. The source comparison shows which figures would change in same-organisation dependent reports. A parent publication leaves each dependent report’s current release in place. The CLI equivalent is `uv run manage.py queue_shared_release REPORT SOURCE_RELEASE`.

Use **Inspect Tableau metadata** in the report inventory to extract and save workbook labels, exposed connection types and calculated field markers. Try `reports/data/first-degree-demo.twb`. Record who reviewed the metadata and what still needs to be reconciled. A calculation still requires manual migration. The import status page records who submitted the file and who first accepted its mapping revision. The migration package includes an editable Power BI project under `power-bi/Enrolments.pbip`, with a release verification page. The public version uses the pinned CSV URL. Workspace downloads use the bundled CSV through the editable `CsvPath` in Power Query. Refresh and check that every row says **Matches** before comparing the figures and loaded release with Excel. To export a native `.pbit`, use Power BI Desktop’s **File → Export → Power BI template**.

Optional AI mapping requires `WORKBENCH_MAPPING_AI_MODEL` and `WORKBENCH_MAPPING_AI_API_KEY` on the server. Clicking **Suggest mapping** sends the source headers and the requested approved definition to the model. It does not send rows or apply the result. Run `uv run manage.py evaluate_mapping` for the alias baseline, and add `--live` to compare model suggestions on the fixed synthetic cases.

The authenticated API uses Django sessions and CSRF. Submit multipart `source_file`, `label`, and optional JSON `mapping`, `contract_revision`, `source_url`, `publication_id` and `methodology_url` to `POST /api/v1/reports/{report}/imports`, then follow its status URL. Use `POST /api/v1/reports/{report}/comparisons` with `kind` and `release_id`. For a migration reconciliation, send `verified_release: true` and an `expected` array of `metric_id`, `value`, and optional `rebuilt_level`, `tolerance` and `equivalence`. A `rebuilt_level` that differs from the metric requires an `equivalence` reason. Release comparisons return findings for review. Submit `finding_id` and `reason` to `POST /api/v1/comparisons/{id}/decisions`, then `comparison_id` and `notes` to the report's `/publish` endpoint. Rollback takes `release_id`, `version`, and `reason`.

</details>

<details>
<summary><b>The UK demo report: data, feeds and Excel Desktop check</b></summary>

The seed uses eight rounded, unsuppressed counts transcribed from the [Figure 3 metadata](https://www.hesa.ac.uk/data-and-analysis/sb273/figure-3), the [SB273 numbers bulletin](https://www.hesa.ac.uk/news/27-01-2026/sb273-higher-education-student-statistics/numbers), and the [HESA release summary](https://www.hesa.ac.uk/news/27-01-2026/uk-he-student-numbers-fall-second-year-in-a-row). Source credit goes to HESA (part of Jisc), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). HESA’s raw Figure 3 CSV returned HTTP 403 during implementation. The manifest records the SHA-256 of the bundled transcription and a separate SHA-256 of the normalized export.

The current CSV is revalidatable. The pinned CSV always addresses one release ID. Each returns the complete eight-row demo export, with a single release ID across its rows. Both are available from the report, along with the manifest and a portable Power Query script.

Run the PostgreSQL-backed checks with `uv run pytest` after starting the database and running `npm ci`.

### Verify the workbook in Excel Desktop

1. While the app is running, download the current workbook and open it in Excel Desktop. If prompted, enable external connections and choose Anonymous authentication.
2. Select **Data → Refresh All**. Wait for the Enrolments query to finish. On the **Report** sheet, confirm that **Loaded release** is `sb273-figure-3-extract-v1`. **Source** shows the generated release's source only while that release is loaded. After a refresh to a different release, it points to that release's manifest.
3. Compare the three exact lookups and the separately published total with the report and HESA sources below.
4. Save, close, and reopen the workbook. Repeat the refresh and comparison. The **Data** sheet contains the single connected query table. Use the pinned workbook to refresh against the original release after the current feed changes.

| Academic year | Level of study | Published enrolments |
| --- | --- | ---: |
| 2024/25 | First degree | 1,920,660 |
| 2023/24 | First degree | 1,897,635 |
| 2024/25 | Postgraduate | 796,550 |
| 2024/25 | All levels of study (published total) | 2,863,180 |

The workbook includes cached data. A workbook that opens and displays the right figures still needs a successful **Refresh All** to establish that its connection works. Automated tests verify the feed and workbook package. The Excel Desktop close/reopen acceptance check requires Excel Desktop.

</details>

<details>
<summary><b>Identity and deployment</b></summary>

Use `uv run manage.py grant_workbench_access USER public-demo ROLE` to assign an existing Django account. A reader can retrieve approved workspace snapshots and comparison history. Analysts can upload and reconcile, reviewers can accept findings, and publishers can publish and roll back.

For local Keycloak, set `WORKBENCH_KEYCLOAK_ADMIN_PASSWORD` and run `docker compose -f compose.keycloak.yaml up -d`. In the [local admin console](http://127.0.0.1:8082), create an account in the `workbench` realm, set its password, and copy the user ID. Configure Django before starting the server:

```sh
export WORKBENCH_OIDC_ISSUER=http://127.0.0.1:8082/realms/workbench
export WORKBENCH_OIDC_CLIENT_SECRET=workbench-local-oidc
export WORKBENCH_OIDC_CALLBACK_URL=http://127.0.0.1:8000/accounts/institution/callback/
uv run manage.py grant_workbench_access USER public-demo analyst --oidc-subject KEYCLOAK_USER_ID
```

For deployment, configure a reachable domain and private, managed PostgreSQL and S3-compatible storage. Place the following variables in a private `.env.production` on the server. Configure the storage provider's runtime credentials separately.

```
WORKBENCH_DEBUG=0
WORKBENCH_DOMAIN=workbench.example.org
WORKBENCH_ALLOWED_HOSTS=workbench.example.org
WORKBENCH_PUBLIC_BASE_URL=https://workbench.example.org
WORKBENCH_SECRET_KEY=<random deployment secret>
WORKBENCH_DB_HOST=<managed PostgreSQL hostname>
WORKBENCH_DB_PORT=5432
WORKBENCH_DB_NAME=workbench
WORKBENCH_DB_USER=<database role>
WORKBENCH_DB_PASSWORD=<database password>
WORKBENCH_DB_SSLMODE=require
WORKBENCH_PRIVATE_S3_BUCKET=<private bucket>
```

```sh
docker compose -f compose.production.yaml build
docker compose -f compose.production.yaml run --rm web python manage.py migrate
docker compose -f compose.production.yaml run --rm web python manage.py seed_workbench
docker compose -f compose.production.yaml up -d
```

Use your managed database's backup schedule and restore into a fresh database. Review the configured bucket's object backup and retention separately. For local PostgreSQL, a backup and restore drill uses a fresh target database:

```sh
docker compose exec -T db pg_dump -U workbench -Fc workbench > workbench.dump
docker compose exec -T db createdb -U workbench workbench_restore
docker compose exec -T db pg_restore -U workbench --exit-on-error -d workbench_restore < workbench.dump
WORKBENCH_DB_NAME=workbench_restore uv run manage.py check --database default
```

Confirm a restored report has the expected release IDs and export hashes. Restore the private source objects under their original storage keys before retrying an import. Monitor `/healthz/` for liveness and `/readyz/` for database readiness.

</details>

## Security

The defaults are for local development: debug mode, a throwaway Django key, the `workbench` database password and a local Keycloak client secret. Replace all of them before exposing the app, as described under **Identity and deployment**. See [SECURITY.md](SECURITY.md).

## License

The code is released under the [MIT License](LICENSE). The bundled data files are not covered by it: they keep the licences listed below.

## Data credits

- Welsh enrolment data: StatsWales and Medr, from the HESA student record, [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
- UK enrolment figures: HESA (part of Jisc), SB273, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

This is an independent project. It is not affiliated with or endorsed by HESA, Jisc, Medr or the Welsh Government.
