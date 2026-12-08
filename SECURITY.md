# Security

## Reporting a vulnerability

Please report it privately through **Security → Report a vulnerability** on this repository. Do not open a public issue.

## Development defaults are not deployment settings

These values are in the repository on purpose so the project runs on a laptop. They protect nothing:

| Value | Used by | Before deploying |
| --- | --- | --- |
| `django-insecure-local-workbench-development-only` | Django, only while `WORKBENCH_DEBUG=1` | Set `WORKBENCH_DEBUG=0` and your own `WORKBENCH_SECRET_KEY` |
| `workbench` database user and password | `compose.yaml` and CI | Use your own database credentials |
| `workbench-local-oidc` | The local Keycloak realm | Register your own client and secret |

`WORKBENCH_DEBUG` defaults to `1`. `compose.production.yaml` sets it to `0`; any other deployment has to set it.
