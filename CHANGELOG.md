# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

---

## [2.2.1] - 2026-12-21

### Fixed
- **`testrun_analyze` could hide a failure.** Results sharing a name in one run
  were taken for retries and only the last one counted, so a failing data set or
  browser vanished behind a later pass. Each now stays a result of its own
  (`#2`, `#3`), and the recommendations point them out
- **`testrun_analyze` listed a regression as flaky** when the test had passed on
  retry in some earlier run
- **`testrun_analyze` rejected a whole report directory** over one XML file that is
  not a JUnit report, such as TestNG's own. It is skipped and reported
- **`xray_import_results` garbled names** in report text that declares an encoding
  other than UTF-8, which made Xray create wrongly named Tests
- **Xray writes that time out** no longer read as "could not connect": the message
  says the write may have gone through and to check Jira before retrying
- **`testcase_from_openapi`**: required body fields are tested even when the document
  forgets `requestBody.required` (listed under `spec_gaps`); fields are kept when
  `oneOf`/`anyOf` is combined with `allOf` or `properties`; limits respect
  `multipleOf`; the valid request no longer holds values the schema rejects; and an
  impossible date in a YAML document no longer fails the tool
- **`testcase_mobile`** cases had no id
- **`browserstack_analyze_build`** treated all unnamed sessions as one test
- **An unreadable workspace file** now gives the reason instead of a generic error

### Changed
- **Xray, SonarQube and BrowserStack connections use `HTTPS_PROXY`/`HTTP_PROXY`.**
  They ignored it before. If the variable is set but Jira or SonarQube is internal,
  add its host to `NO_PROXY`
- GitHub release notes are taken from this file

---

## [2.2.0] - 2026-12-21

### Security
- **The mcp floor is now 2.2.0.** 2.0.x and 2.1.x carry five published
  vulnerabilities (CVE-2026-59951, CVE-2026-115563, CVE-2026-116684,
  CVE-2026-116685, CVE-2026-116686), all fixed in 2.2.0. They sit in the SDK's
  HTTP server, client and OAuth code, which QA-MCP's stdio server does not use,
  but `pip install` could still resolve to an affected version
- **`uv.lock` still pinned mcp 1.26.0**, untouched since before the 2.x
  migration, so a locked install could not start the server at all and carried
  other vulnerable dependencies. Regenerated; `pip-audit` reports none. A test
  now fails when the lock falls below the declared mcp floor

### Added
- **`testrun_analyze`**: reads JUnit XML from any runner and Playwright's JSON
  report, groups the latest failures by cause, separates regressions (passed, now
  failing) from flaky tests (outcome keeps changing, or changed on retry), and
  shows which tests fail in only some browsers
- **`testcase_from_openapi`**: test cases from OpenAPI 3.0/3.1 and Swagger 2.0,
  one per concern and endpoint, plus a list of what the document leaves undefined
- **`testdata_boundary`** and **`testdata_pairwise`**: boundary value analysis,
  and pairwise combinations with constraints. Both deterministic
- **`testcase_find_duplicates`**: near-duplicates, ignoring template phrasing
  that every generated case shares
- **`testcase_export`**: Gherkin, CSV, Markdown, and pytest, Playwright
  (TypeScript and Python) and Appium skeletons, marked as not implemented so they
  never count as passed
- **`testcase_mobile`**: cases for what breaks on a phone: interruptions, updates,
  permissions, offline use, deep links, biometrics, payments
- **`testdata_device_matrix`**: the fewest devices or browsers that represent every
  platform, every common OS version, and a target share of your users
- **BrowserStack integration**, read-only and off by default:
  `browserstack_list_builds` and `browserstack_analyze_build`, which tells tests
  failing everywhere from those failing only on some devices
- **`xray_import_results`**: imports a JUnit report as a Test Execution, on Cloud
  and Server/DC. Published only with `QA_MCP_ENABLE_WRITE_TOOLS`
- **`QA_MCP_WORKSPACE_DIR`**: lets tools take a path instead of the content. Off
  by default, confined to that directory, read-only
- Prompts `triage-test-failures` and `design-api-tests`
- New dependencies: `defusedxml` and `pyyaml`
- **SonarQube integration**, read-only and off by default:
  `sonar_verify_connection`, `sonar_quality_gate`, `sonar_search_issues` and
  `sonar_coverage_gaps`, published only when `QA_MCP_SONAR_ENABLED` is true.
  Configured through `QA_MCP_SONAR_*` and validated at startup like the Jira
  tenant. Needs SonarQube Server 10.2+ or SonarQube Cloud

### Changed
- The README is rewritten, with the Turkish version in `README.tr.md`

### Fixed
- **Error messages reach the client again.** mcp 2.x hides the text of any
  exception it does not recognise, so a missing project key or a rejected Jira
  or SonarQube token showed only "Error executing tool ..."
- **`xray_search_tests` failed on Jira Cloud.** Atlassian removed
  `/rest/api/3/search`, which now answers 410 Gone. Cloud uses `/search/jql`;
  Server/DC is unchanged. The new endpoint reports no total, so `total` is null
  when there are more matches than were returned
- **`QA_MCP_LOG_LEVEL` had no effect.** The SDK installs a root log handler when
  the server is built, which made the later `basicConfig` call a no-op
- Request URLs, which carry argument values such as project and issue keys, are
  no longer logged at INFO by the HTTP client
- The output-schema test no longer depends on the generated titles that newer
  mcp releases leave out of published schemas

---

## [2.1.1] - 2026-09-02

Both fixes came out of driving the server, over stdio, against a contract
simulator that speaks real HTTP and returns 404 for any path it does not
implement. The unit tests missed both.

### Fixed
- **Test steps were still lost on part of the Xray Server/DC estate.** Xray's
  own OpenAPI spec for REST 2.0 documents the step collection as
  `/test/{key}/steps`, while its reference pages show `/test/{key}/step`, and
  both spellings are live. The client used the singular form, so an instance
  serving the plural one imported zero steps and reported only a warning. The
  first step now tries the spelling the configured API version documents and
  falls back to the other on a 404, then reuses whichever answered; a non-404
  failure is not retried, since that endpoint exists and genuinely failed
- **The Xray Cloud token was re-fetched on every tool call.** Each call builds
  its own client, so caching the token on the instance meant authenticating
  again every time, despite Xray issuing it for 24 hours. The cache is now
  process-wide and guarded by a lock
- The raven base path follows `QA_MCP_XRAY_API_VERSION` instead of being pinned
  to `1.0`
- **Dependency pins tightened by accident in 2.1.0.** The release bump was a
  blanket search-and-replace of the old version string, which also appears
  inside dependency specifiers, so `pydantic>=2.0.0` and
  `pydantic-settings>=2.0.0` silently became `>=2.1.0`. Restored, and the bump
  is now `scripts/bump_version.py` (`make bump VERSION=…`), which edits one
  anchored line per file and fails if an anchor is missing. A test rejects any
  dependency pin carrying the package's own version

### Changed
- `api_used` now names the endpoint that worked, e.g.
  `jira-rest+xray-raven/steps`, so which spelling a tenant serves is visible in
  the result rather than having to be inferred

---

## [2.1.0] - 2026-09-02

### Fixed
- **Test steps were silently dropped when creating an Xray test.** Creation went
  through the Jira issue API, which stores no test steps: on Xray Cloud they
  live outside Jira entirely, reachable only through Xray's GraphQL API, and on
  Server/Data Center they are served from `/rest/raven`. The call reported
  success and produced a Test with no steps. Creation now routes by deployment,
  and a test whose steps cannot be imported is refused rather than created empty
- `xray_create_test` reports `steps_imported` and `api_used`, so a partial
  import on Server/DC — where creating the issue and posting the steps are
  separate calls — is visible instead of hidden

### Added
- `QA_MCP_XRAY_DEPLOYMENT` (`cloud` or `server`), which selects the Xray API
- `QA_MCP_XRAY_CLIENT_ID` / `QA_MCP_XRAY_CLIENT_SECRET`: the Xray Cloud API Key.
  On Cloud, Jira and Xray are separate services with separate credentials — a
  Jira API token does not reach test steps. The key is exchanged for a token at
  `/api/v2/authenticate` and reused until it ages out
- `xray_verify_connection` now reports whether Xray's own API is reachable and
  names the variables still missing, rather than leaving the gap to surface on
  the first write

### Security
- GraphQL values travel as variables rather than interpolated text, so a summary
  containing quotes or braces cannot corrupt or inject into the query

### Documentation
- `docs/ENTERPRISE-SETUP.md` gains a section on where credentials belong: a
  stdio MCP server does not inherit the shell environment, so an MCP client's
  `env` block is the right place and `.env` is for Docker, systemd and local
  development. QA-MCP never prompts for a token, which would put it in the
  model's context

---

## [2.0.0] - 2026-09-02

Migrates to the mcp 2.x SDK and makes QA-MCP configurable for an organisation
that wants to point it at its own Jira/Xray tenant and its own quality bar.

### Breaking
- **Requires the mcp 2.x SDK** (`mcp>=2.1.0,<3.0.0`). The server is rebuilt on
  `MCPServer`; the 1.x decorator API it used no longer exists
- Result attribute names follow the SDK's move to snake_case
  (`input_schema`, `output_schema`, `is_error`, `structured_content`). The wire
  format is unchanged, so MCP clients are unaffected; code driving the server
  as a library is not
- The pre-1.0.3 dotted tool aliases (`testcase.lint`, ...) are no longer
  published by default. Set `QA_MCP_LEGACY_TOOL_ALIASES=true` to restore them
- Environment variables are namespaced: `QA_MCP_LOG_LEVEL`,
  `QA_MCP_AUDIT_LOG_ENABLED`, `QA_MCP_ENABLE_WRITE_TOOLS`. The unprefixed 1.x
  spellings are still accepted so existing deployments keep working
- `ENABLE_WRITE_TOOLS` is no longer inert: it publishes a tool that writes to
  Jira and is rejected at startup unless a tenant is configured

### Added

#### Enterprise configuration
- `qa_mcp.config`: typed, environment-driven settings for the server, the
  quality gate and the Jira/Xray tenant. A contradictory configuration is
  rejected at startup with a message naming the variable, rather than failing
  on the first tool call
- `qa-mcp --check-config` validates the configuration, reports what the
  deployment would expose, and exits non-zero when it is wrong
- Credentials are held as `SecretStr`: absent from `repr()`, from
  `--check-config` output and from error details

#### Jira/Xray integration
- `xray_verify_connection`, `xray_get_test`, `xray_search_tests` — read-only,
  published only once a tenant is configured
- `xray_create_test` — published only when writes are explicitly enabled, and
  re-checked inside the client so a registration mistake cannot reach a write
- Jira Cloud (`basic`) and Server/Data Center (`token`) authentication, with
  per-tenant custom field mappings and a configurable API version

#### Configurable quality gate
- `QA_MCP_LINT_MINIMUM_SCORE`, `QA_MCP_LINT_STRICT_MINIMUM_SCORE` and
  `QA_MCP_LINT_MAX_STEPS`
- `QA_MCP_LINT_DISABLED_RULES` switches rules off and refunds their score by
  exactly the penalty published in the lint-rules resource, so a disabled rule
  does not keep costing points

#### Core
- `qa_mcp.core.results`: Pydantic result models are now the single definition of
  what a tool returns. The published `outputSchema` is generated from them,
  replacing hand-written JSON Schemas that could drift from the code
- Audit logging moved to an MCP extension interceptor, and reports a failed call
  as an error — the runtime converts a raising tool into an error result below
  the interceptor, so catching exceptions alone had logged it as a success
- Argument *names* are audited; argument values never are

#### CI/CD
- Every organisation-specific name in the Jenkins pipeline is a build parameter
  with a default: SonarQube server, scanner tool, project key, interpreter,
  Docker registry and credentials id. Image publishing is opt-in
- `make check-config`, and a `sonar` target that requires `SONAR_HOST_URL` and
  `SONAR_TOKEN` rather than assuming them

### Documentation
- `docs/ENTERPRISE-SETUP.md`: connecting a tenant, enabling writes, setting a
  quality bar, credential handling and troubleshooting
- `.env.example`, kept in step with the settings models by a test

---

## [1.1.0] - 2026-09-02

### Fixed
- Pinned `mcp` to `>=1.9.0,<2.0.0`. The previous unbounded `mcp>=1.0.0` let a
  fresh install resolve to mcp 2.x, which removed the decorator-based low-level
  server API, so the server crashed at import with
  `AttributeError: 'Server' object has no attribute 'list_tools'`
- Fixed every MCP resource being unreadable. `read_resource` compared the
  runtime's `AnyUrl` argument against string keys, so all five `qa://` resources
  failed with `Unknown resource`. URIs are now normalized (trailing slash
  tolerated) before lookup
- Fixed `testcase_lint` being unable to lint substandard test cases. Strict
  Pydantic validation aborted before any rule ran, so every test case that
  violated the standard — including the shipped `qa://examples/bad`
  anti-patterns — came back as score 0 with a raw validation dump instead of
  actionable issues. Linting now runs against a permissive `TestCaseDraft`
  model, and standard conformance is reported separately
- The MCP handshake now reports the QA-MCP version instead of the MCP SDK's

- `testcase_generate` crashing on short input. A brief feature and criterion
  produced a title under the standard's 10-character minimum, which failed
  validation and took the whole call down
- `testcase_normalize` returning `null` plus a raw Pydantic error whenever the
  source content fell short of the standard (short Markdown titles, one-word
  plain text). All formats now go through a single promotion step that pads what
  is missing and reports every adjustment
- `testcase_to_xray` silently dropping `expected_result`: Xray has no field for
  it, and the warning claimed it had been folded into the description when it
  had not. It is now rendered into the description body
- `testcase_to_xray` warning about `scenario_type`, `risk_level` and `test_type`
  on every single conversion. Those fields always hold a default, so the
  "unmapped" report fired unconditionally; the report now separates fields
  embedded in the description from genuinely unmapped ones
- `testcase_to_xray` ignoring the test case's own `test_type` and always
  emitting `Manual` unless the caller passed an override
- `suite_compose` raising an uncaught `ValueError` for an unrecognised target,
  and silently applying regression rules to `integration` and `performance`
- `suite_coverage_report` discarding malformed test cases with a bare
  `except: continue`, so the reported percentages excluded them without saying
  so. Skipped cases are now returned in `skipped_testcases`
- The `resources/` directory shipped as dead weight. `load_resource_file()` was
  never called and its path resolved outside an installed package, so the JSON
  was unreachable while a hand-maintained duplicate in
  `resources/standards.py` served the actual content - and the two had already
  drifted apart. The JSON is now the single source of truth, packaged under
  `qa_mcp/resources/data/` and read through `importlib.resources`
- Broken documentation links in README: they pointed at `google.com/search?q=`
  instead of the files

### Changed
- Enhanced README badges with CI status and code coverage
- `qa://standards/testcase/v1`, `qa://checklists/lint-rules/v1` and
  `qa://mappings/xray/v1` now serve the fuller JSON definitions that were
  previously unreachable, replacing the abridged in-code copies
- `convert_to_xray(test_type=...)` defaults to `None`, meaning "use the test
  case's own `test_type`", instead of hardcoding `"Manual"`
- The `call_tool` handler returns a `dict` (structured content) rather than a
  list of `TextContent`; MCP clients are unaffected, direct library callers
  should read the result dict instead of parsing `result[0].text`
- The `BAD-002` example's title now really exceeds 200 characters, as its own
  documented problem list always claimed

### Removed
- The repository-level `resources/` directory and the unused
  `load_resource_file()` helper; the content moved into the package

### Added

#### MCP protocol revision 2025-11-25
- `outputSchema` on all nine tools, so results are returned as validated
  `structuredContent` instead of a JSON string the client has to parse
- `ToolAnnotations` on all nine tools (`readOnlyHint`, `destructiveHint`,
  `idempotentHint`, `openWorldHint`) — every QA-MCP tool is a pure function
- `title` display names on tools, resources and prompts
- `qa://examples/{quality}` resource template plus a completion handler for its
  argument and for prompt arguments
- Failed tool calls now set `isError`; previously a failure was returned as a
  successful result whose payload happened to mention an error
- `integration` and `performance` suite targets, with their own selection rules

#### CI/CD
- `Jenkinsfile`: declarative pipeline with static analysis, tests, security
  scanning, SonarQube analysis and a blocking quality gate
- `sonar-project.properties` importing the Ruff, MyPy, Bandit, coverage and
  JUnit reports the build produces
- `Makefile` exposing every CI stage as a local target, so a failing build is
  reproducible with the same command
- `docker-compose.sonarqube.yml` for a local SonarQube instance
- `docs/CI-CD.md` documenting the required plugins and configuration
- `ci` optional-dependency group (bandit, pip-audit, build)
- `tests/test_ci_config.py` asserting the cross-references between the
  Jenkinsfile, Makefile and SonarQube configuration

#### Lint rules
- `test_data.hardcoded_credentials` (error): a credential-shaped literal in the
  executable flow. The shipped `BAD-003` anti-pattern documents this as a
  security risk, but no rule caught it - it scored 89/B
- `test_data.hardcoded_identity` (warning): an identifier such as an email
  inlined into a step without being declared as test data
- `test_data.not_parameterized` (warning): literal values in steps with no
  `test_data` at all, so the test only ever works for one data set

Preconditions are exempt: naming the test account there is normal practice, the
smell is a literal baked into the steps. `BAD-003` now scores 57/F.

#### Core
- `TestCaseDraft` / `TestStepDraft`: permissive models for quality analysis.
  `TestCase` is now a strict subclass that re-declares the standard's constraints
- `schema_valid` and `schema_errors` fields on `testcase_lint` responses
- `title.max_length` lint rule (over-long titles were documented as a defect but
  had no rule)
- Regression tests for the MCP resource and prompt handlers, exercised through
  the SDK types the runtime actually passes
- Pre-commit hooks configuration for automated code quality checks
- Comprehensive CONTRIBUTING.md guide
- Dependency locking with uv

### Documentation
- `docs/CI-CD.md`: Jenkins and SonarQube setup, required plugins, and the
  report contract between the Makefile, the pipeline and Sonar
- `docs/MCP-2.x-MIGRATION.md`: migration plan for the mcp 2.x SDK, with every
  API difference verified against mcp 2.1.1 rather than taken from release notes
- Documented the `integration` and `performance` suite targets and the new
  `schema_valid` lint response fields in USAGE.md
- Added PyPI publishing workflow and documentation
- Created GitHub release template
- Aligned core documentation with the shipped stdio-only runtime model and public MCP surface

---

## [1.0.4] - 2026-04-14

### Fixed
- Formatted the MCP server module to satisfy the strict Ruff formatting gate in CI
- Rolled forward the client-compatible tool name release into a clean `1.0.4` publish target

### Documentation
- Synchronized PyPI, Docker, compose, and publishing references to `1.0.4`

---

## [1.0.3] - 2026-04-14

### Fixed
- Renamed public MCP tool names to underscore format so strict MCP clients accept the server tool list
- Preserved backward compatibility by continuing to accept legacy dotted tool aliases on tool calls
- Synchronized PyPI package version, Docker image metadata, and compose defaults to `1.0.3`

### Documentation
- Updated README, usage guide, prompt templates, and Docker Hub description to reflect the client-safe tool names

---

## [1.0.2] - 2026-04-03

### Fixed
- Preserved `labels` when JSON normalization falls back to manual field mapping
- Corrected plain-text normalization for short freeform notes
- Corrected Gherkin parsing so `And` lines after `When` remain part of the action flow
- Fixed Xray custom field mapping for `estimated_duration_minutes`
- Synchronized PyPI package version and Docker image metadata to `1.0.2`

### Documentation
- Rewrote README in bilingual English/Turkish format with accurate runtime, roadmap, and capability coverage
- Updated usage, Docker, and publishing guides to match the shipped MCP surface and release flow

---

## [1.0.0] - 2025-01-15

### Added

- Initial release of QA-MCP
- **Tools:**
  - `testcase.generate` - Feature açıklamasından test case üretimi
  - `testcase.lint` - Test case kalite analizi ve skorlama
  - `testcase.normalize` - Farklı formatları standarda çevirme
  - `testcase.to_xray` - Xray import formatına dönüştürme
  - `suite.compose` - Smoke/Regression/E2E suite kompozisyonu
  - `suite.coverage_report` - Kapsama raporu oluşturma
- **Resources:**
  - `qa://standards/testcase/v1` - Test case standardı
  - `qa://checklists/lint-rules/v1` - Lint kuralları
  - `qa://mappings/xray/v1` - Xray alan eşlemesi
  - `qa://examples/good` - İyi test case örnekleri
  - `qa://examples/bad` - Kötü test case örnekleri
- **Prompts:**
  - `create-manual-test` - Manual test oluşturma şablonu
  - `select-smoke-tests` - Smoke test seçim şablonu
  - `generate-negative-scenarios` - Negatif senaryo üretim şablonu
  - `review-test-coverage` - Kapsam analizi şablonu
- **Infrastructure:**
  - Docker multi-arch support (amd64/arm64)
  - stdio transport (default)
  - Audit logging
  - Environment-based configuration

### Security

- Default stdio-only transport for maximum security
- Tool allowlist approach
- Parameter validation on all inputs
- Audit logging for all tool invocations
