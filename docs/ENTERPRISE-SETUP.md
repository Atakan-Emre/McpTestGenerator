# Enterprise setup

QA-MCP runs with no configuration at all: the analysis tools change
nothing and never touch the network. This guide is for connecting it to your
own Jira/Xray tenant and SonarQube, and holding it to your own quality standard.

Everything is environment-driven. There is no config file to fork and no code to
edit.

```bash
qa-mcp --check-config
```

validates what you have set, prints what the server would expose, and exits
non-zero on a bad configuration — run it before wiring QA-MCP into a client.

---

## 1. Start offline

```bash
pip install qa-mcp
qa-mcp --check-config
```

```json
{
  "configuration": {
    "xray": { "enabled": false, "configured": false, "credentials": "unset" },
    "write_tools_enabled": false
  },
  "optional_tools": []
}
```

Seventeen tools, five resources, six prompts. Nothing leaves the process.

---

## 2. Where the credentials go

A stdio MCP server **does not inherit your shell environment**, and `.env` is
read relative to the server's working directory, which the client chooses. So
the answer depends on how QA-MCP is launched:

| Launched by | Put the credentials in |
| --- | --- |
| An MCP client (Cursor, VS Code, …) | the client config's `env` block — see [§6](#6-client-configuration) |
| Docker | `--env-file .env`, or your orchestrator's secrets |
| systemd / a shell | real environment variables, or `.env` in the working directory |

`.env.example` exists for the second and third rows. Copy it to `.env` and fill
it in; `.env` is git-ignored and the example carries no real values.

**QA-MCP never asks for a token interactively.** An MCP server can prompt the
user mid-call, but the answer would travel through the model's context and into
the transcript. Credentials are read from the environment at startup instead,
where the model never sees them.

For a shared repository, reference variables rather than pasting secrets:

```json
{ "env": { "QA_MCP_XRAY_API_TOKEN": "${QA_MCP_XRAY_API_TOKEN}" } }
```

---

## 3. Connect a Jira/Xray tenant

### Jira Cloud needs two credentials

This surprises people, so it is worth stating plainly: **Jira and Xray are
separate services on Cloud, with separate credentials.**

| Credential | Where it comes from | What it reaches |
| --- | --- | --- |
| Jira API token | <https://id.atlassian.com/manage-profile/security/api-tokens> | Reading and creating issues |
| Xray API Key (client id + secret) | Jira → Apps → Xray → Global Settings → API Keys | **Test steps**, and everything else Xray owns |

Xray Cloud keeps test steps outside Jira and exposes them only through its own
API. A Test created through the Jira issue API alone is a Test **with no
steps** — it looks like success and is not. QA-MCP refuses that rather than
producing it: a test case with steps and no Xray API Key is an error naming the
variables to set.

```bash
QA_MCP_XRAY_ENABLED=true
QA_MCP_XRAY_DEPLOYMENT=cloud
QA_MCP_XRAY_BASE_URL=https://your-tenant.atlassian.net
QA_MCP_XRAY_API_VERSION=3

# Jira — reads and creates issues
QA_MCP_XRAY_AUTH_MODE=basic
QA_MCP_XRAY_EMAIL=qa-automation@your-company.com
QA_MCP_XRAY_API_TOKEN=<Jira API token>

# Xray — test steps
QA_MCP_XRAY_CLIENT_ID=<Xray API Key client id>
QA_MCP_XRAY_CLIENT_SECRET=<Xray API Key client secret>

QA_MCP_XRAY_PROJECT_KEY=QA
```

QA-MCP exchanges the API Key for a token at
`https://xray.cloud.getxray.app/api/v2/authenticate` and reuses it — Xray
issues it for 24 hours — then creates tests through Xray's GraphQL API so the
steps travel with the issue.

### Jira Server / Data Center needs one

Xray runs inside Jira there, under `/rest/raven`, and accepts the same
credentials. No API Key, no second secret.

```bash
QA_MCP_XRAY_ENABLED=true
QA_MCP_XRAY_DEPLOYMENT=server
QA_MCP_XRAY_BASE_URL=https://jira.internal.your-company.com
QA_MCP_XRAY_API_VERSION=2
QA_MCP_XRAY_AUTH_MODE=token
QA_MCP_XRAY_API_TOKEN=<personal access token>
QA_MCP_XRAY_PROJECT_KEY=QA
```

QA-MCP creates the issue through Jira, then posts each step to
`/rest/raven/1.0/api/test/{key}/step`. Those are two calls, so the issue can
exist while a step upload fails; the result reports how many steps actually
landed rather than hiding a partial import.

### Verify

```bash
qa-mcp --check-config
```

Then, from your MCP client, call `xray_verify_connection`. It reports the Jira
account **and** whether Xray's own API is reachable:

```json
{
  "connected": true,
  "deployment": "cloud",
  "account": { "display_name": "QA Bot" },
  "xray_api": {
    "reachable": false,
    "detail": "Xray API anahtarı ayarlanmamış; test adımları aktarılamaz.",
    "missing_settings": ["QA_MCP_XRAY_CLIENT_ID", "QA_MCP_XRAY_CLIENT_SECRET"]
  }
}
```

A configuration that is switched on but incomplete is rejected **at startup**:

```
Yapılandırma hatası:
  QA_MCP_XRAY_ENABLED is true but QA_MCP_XRAY_API_TOKEN is not set.
```

### Custom fields

Xray custom field ids differ per tenant. Read them from your Jira
administration screen and map them by QA-MCP field name:

```bash
QA_MCP_XRAY_CUSTOM_FIELDS={"risk_level":"customfield_10001","scenario_type":"customfield_10002"}
```

`xray_get_mapping_template` lists which QA-MCP fields are mappable.

## 4. Enable writes — deliberately

Read tools cannot change anything in Jira. Creating issues is separate and off
by default:

```bash
QA_MCP_ENABLE_WRITE_TOOLS=true
```

This publishes two additional tools, annotated as non-read-only so clients
prompt for approval:

- `xray_create_test` takes the payload `testcase_to_xray` produced.
- `xray_import_results` imports a JUnit report as a Test Execution. Xray matches
  each result to an existing Test and **creates a new Test for every one it
  cannot match**, so try it against a sandbox project first.

Two guards sit behind it:

- A configuration that enables writes without a tenant is **rejected at
  startup** — QA-MCP will not promise a write it cannot perform.
- The client checks the flag again on every write call, so a mistake in tool
  registration cannot create issues in your Jira.

Recommended: leave writes off for shared or agent-driven deployments, and enable
them only in a deployment whose token is scoped to a sandbox project.

---

## 5. Set your own quality bar

The shipped standard is a starting point, not a mandate.

```bash
# Fail anything below 75 instead of the default 60
QA_MCP_LINT_MINIMUM_SCORE=75

# Your team splits test cases sooner than the default 15 steps
QA_MCP_LINT_MAX_STEPS=10

# Rules you do not enforce; ids come from qa://checklists/lint-rules/v1
QA_MCP_LINT_DISABLED_RULES=["tags.recommended","requirements.recommended"]
```

A disabled rule raises no issue **and costs no points** — the score is refunded
by exactly the penalty published in the lint-rules resource, so a team that
switches a rule off is not quietly still penalised by it.

Raising only `QA_MCP_LINT_MINIMUM_SCORE` carries the strict threshold up with
it. Setting both to contradictory values is rejected.

---

## 6. Client configuration

### Desktop clients

In the client's MCP configuration file:

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "qa-mcp",
      "env": {
        "QA_MCP_XRAY_ENABLED": "true",
        "QA_MCP_XRAY_BASE_URL": "https://your-tenant.atlassian.net",
        "QA_MCP_XRAY_AUTH_MODE": "basic",
        "QA_MCP_XRAY_EMAIL": "qa-automation@your-company.com",
        "QA_MCP_XRAY_API_TOKEN": "<token>",
        "QA_MCP_XRAY_PROJECT_KEY": "QA",
        "QA_MCP_LINT_MINIMUM_SCORE": "75"
      }
    }
  }
}
```

### Docker

```bash
docker run -i --rm --env-file .env atakanemree/qa-mcp:latest
```

Pass the token through `--env-file` or your orchestrator's secret mechanism —
never bake it into an image.

---

## 7. Connect SonarQube

Independent of Jira: enable either, both, or neither. Everything here is
read-only.

```bash
QA_MCP_SONAR_ENABLED=true
QA_MCP_SONAR_DEPLOYMENT=server            # or 'cloud' for SonarQube Cloud
QA_MCP_SONAR_BASE_URL=https://sonar.your-company.com
QA_MCP_SONAR_TOKEN=<user token>
QA_MCP_SONAR_PROJECT_KEY=<project key>
```

- Create a **user** token (My Account → Security) for an account with *Browse*
  on the project. A project or global *analysis* token can only submit scans.
- SonarQube Server **10.2 or later** is required. Branch and pull request
  arguments need an edition that analyses them; Community Build does not.
- Call `sonar_verify_connection` first. It checks the token and whether the
  default project is readable.

A typical flow: `sonar_coverage_gaps` finds the untested files,
`testcase_generate` drafts cases for that module, `testcase_lint` scores them,
and `testcase_to_xray` prepares them for Jira.

`sonar_coverage_gaps` reports `coverage_reported: false` when the analysis
imported no coverage report. An empty file list means "fully covered" only when
that flag is true.

---

## 8. Connect BrowserStack

Read-only, and independent of the other integrations.

```bash
QA_MCP_BROWSERSTACK_ENABLED=true
QA_MCP_BROWSERSTACK_USERNAME=<username>
QA_MCP_BROWSERSTACK_ACCESS_KEY=<access key>
QA_MCP_BROWSERSTACK_REGION=us             # or eu, uk, in, au
```

Both credentials are on the BrowserStack account settings page. Call
`browserstack_list_builds` to check them, then pass a `build_id` to
`browserstack_analyze_build`. Use `product: "app_automate"` for native apps.

Tests are matched by session name, so name each session after its test and mark
it passed or failed; BrowserStack leaves unmarked sessions as `done`, and they
are reported separately rather than counted as passed. Video, log and public
session links are left out of the output because they open without a login.

---

## 9. Let tools read files

`testrun_analyze`, `testcase_from_openapi` and `xray_import_results` take either
the content or a path. A path keeps a large report out of the model's context,
but it is the model that chooses it, so file access is off until you name one
directory:

```bash
QA_MCP_WORKSPACE_DIR=/path/to/project
```

Only that directory is readable; `..`, absolute paths and symlinks that lead out
of it are refused. Nothing is ever written. Do not point it at your home
directory. With Docker, mount the project read-only:

```bash
docker run -i --rm -v "$PWD:/workspace:ro" \
  -e QA_MCP_WORKSPACE_DIR=/workspace atakanemree/qa-mcp:latest
```

For `testrun_analyze`, each entry is one run, oldest first. A directory of JUnit
files counts as a single run, which is what Surefire and Gradle produce. For
Playwright, prefer its JSON report (`--reporter=json`): the JUnit one does not
say which tests passed only on retry. Results that share a name in one run are
listed separately (`#2`, `#3`), because a retry and another data set look the
same. XML files in the directory that are not JUnit reports are skipped.

---

## Behind a proxy

The integrations honour `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY`. When Jira or
SonarQube is on your own network, add its host to `NO_PROXY`. SOCKS proxies are
not supported.

---

## Credential handling

- Tokens are held as `SecretStr`: they do not appear in `repr()`, in
  `--check-config` output, or in `model_dump()`.
- The audit log records tool names and **argument names**, never argument
  values.
- Jira errors quote the status, method and path plus an actionable hint; they
  never echo the Authorization header.
- SonarQube issues carry the committer's email address; `sonar_search_issues`
  drops it.
- `QA_MCP_XRAY_VERIFY_TLS=false` (and its `SONAR` counterpart) exists for an internal CA in a test
  environment. Do not use it in production.

The `.env` file is git-ignored. `.env.example` carries no real values.

---

## Settings reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `QA_MCP_LOG_LEVEL` | `INFO` | Log level; logs go to stderr |
| `QA_MCP_AUDIT_LOG_ENABLED` | `true` | Log every tool call |
| `QA_MCP_LEGACY_TOOL_ALIASES` | `false` | Also publish the pre-1.0.3 dotted tool names |
| `QA_MCP_ENABLE_WRITE_TOOLS` | `false` | Publish `xray_create_test` and `xray_import_results` |
| `QA_MCP_WORKSPACE_DIR` | — | Directory tools may read files from; unset means none |
| `QA_MCP_LINT_MINIMUM_SCORE` | `60` | Score required to pass |
| `QA_MCP_LINT_STRICT_MINIMUM_SCORE` | `75` | Score required in strict mode |
| `QA_MCP_LINT_MAX_STEPS` | `15` | Steps beyond which a case is flagged |
| `QA_MCP_LINT_DISABLED_RULES` | `[]` | Rule ids to skip, as a JSON array |
| `QA_MCP_XRAY_ENABLED` | `false` | Allow QA-MCP to contact Jira |
| `QA_MCP_XRAY_DEPLOYMENT` | `cloud` | `cloud` or `server`; decides which Xray API is used |
| `QA_MCP_XRAY_BASE_URL` | — | Jira base URL |
| `QA_MCP_XRAY_API_VERSION` | `3` | `3` for Cloud, `2` for Server/DC |
| `QA_MCP_XRAY_AUTH_MODE` | `token` | `basic` (email + token) or `token` (bearer) |
| `QA_MCP_XRAY_EMAIL` | — | Account email; required for `basic` |
| `QA_MCP_XRAY_API_TOKEN` | — | API token or PAT |
| `QA_MCP_XRAY_PROJECT_KEY` | — | Default project key |
| `QA_MCP_XRAY_TEST_ISSUE_TYPE` | `Test` | Issue type used for Xray tests |
| `QA_MCP_XRAY_CLIENT_ID` | — | Xray Cloud API Key client id (Cloud only) |
| `QA_MCP_XRAY_CLIENT_SECRET` | — | Xray Cloud API Key client secret (Cloud only) |
| `QA_MCP_XRAY_CLOUD_BASE_URL` | `https://xray.cloud.getxray.app` | Xray Cloud API host |
| `QA_MCP_XRAY_CUSTOM_FIELDS` | `{}` | QA-MCP field → Jira custom field id |
| `QA_MCP_XRAY_TIMEOUT_SECONDS` | `30` | Per-request timeout |
| `QA_MCP_XRAY_MAX_RETRIES` | `2` | Connection retries |
| `QA_MCP_XRAY_VERIFY_TLS` | `true` | TLS verification |
| `QA_MCP_SONAR_ENABLED` | `false` | Allow QA-MCP to read from SonarQube |
| `QA_MCP_SONAR_DEPLOYMENT` | `server` | `server` or `cloud` |
| `QA_MCP_SONAR_BASE_URL` | — | SonarQube base URL |
| `QA_MCP_SONAR_TOKEN` | — | User token |
| `QA_MCP_SONAR_PROJECT_KEY` | — | Default project key |
| `QA_MCP_SONAR_TIMEOUT_SECONDS` | `30` | Per-request timeout |
| `QA_MCP_SONAR_MAX_RETRIES` | `2` | Connection retries |
| `QA_MCP_SONAR_VERIFY_TLS` | `true` | TLS verification |
| `QA_MCP_BROWSERSTACK_ENABLED` | `false` | Allow QA-MCP to read from BrowserStack |
| `QA_MCP_BROWSERSTACK_USERNAME` | — | Username |
| `QA_MCP_BROWSERSTACK_ACCESS_KEY` | — | Access key |
| `QA_MCP_BROWSERSTACK_REGION` | `us` | `us`, `eu`, `uk`, `in` or `au` |
| `QA_MCP_BROWSERSTACK_TIMEOUT_SECONDS` | `30` | Per-request timeout |
| `QA_MCP_BROWSERSTACK_MAX_RETRIES` | `2` | Connection retries |
| `QA_MCP_BROWSERSTACK_VERIFY_TLS` | `true` | TLS verification |

QA-MCP 1.x read `LOG_LEVEL`, `AUDIT_LOG_ENABLED` and `ENABLE_WRITE_TOOLS`
without the prefix. Those spellings are still accepted so an existing
deployment keeps working; the prefixed names take precedence and are the
documented ones.

---

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `HTTP 401` from `xray_verify_connection` | Jira Cloud needs `auth_mode=basic` with the account email; a bare bearer token is for Server/DC |
| `HTTP 404` on a known issue | `QA_MCP_XRAY_API_VERSION` is wrong — `3` for Cloud, `2` for Server/DC |
| `HTTP 403` | The token authenticates but its owner lacks permission on the project |
| No `xray_*` tools listed | `QA_MCP_XRAY_ENABLED` is not `true`, or the credentials failed validation — run `qa-mcp --check-config` |
| `xray_create_test` missing | `QA_MCP_ENABLE_WRITE_TOOLS` is not `true` |
| "adımlar aktarılamaz" when creating a test | Cloud without an Xray API Key — set `QA_MCP_XRAY_CLIENT_ID` and `QA_MCP_XRAY_CLIENT_SECRET` |
| Test created in Jira but has no steps | `QA_MCP_XRAY_DEPLOYMENT` says `server` on a Cloud tenant, so the raven endpoints 404 — check `steps_imported` in the result |
| Xray API Key rejected | It is created in Xray's own Global Settings, not Jira's; a Jira API token will not work |
| Startup exits with code 2 | The configuration is contradictory; the message names the variable |
