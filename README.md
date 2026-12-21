# QA-MCP v2

[![CI](https://github.com/Atakan-Emre/McpTestGenerator/actions/workflows/ci.yml/badge.svg)](https://github.com/Atakan-Emre/McpTestGenerator/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/qa-mcp.svg)](https://pypi.org/project/qa-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/qa-mcp.svg)](https://pypi.org/project/qa-mcp/)
[![Docker](https://img.shields.io/docker/pulls/atakanemree/qa-mcp.svg)](https://hub.docker.com/r/atakanemree/qa-mcp)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/LICENSE)

English | [Türkçe](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/README.tr.md)

QA-MCP is a [Model Context Protocol](https://modelcontextprotocol.io) server for software testing. It gives an AI assistant one test case standard and deterministic tools to design tests, check their quality, and make sense of the results.

- **Design:** test cases from acceptance criteria, OpenAPI documents and mobile risks; boundary values, pairwise combinations and device matrices that are calculated, not guessed.
- **Control quality:** lint and score cases, find duplicates, report coverage gaps.
- **Automate:** export skeletons for Playwright, Appium and pytest that count as skipped, not passed, until they are implemented.
- **Analyze:** group failures by cause and tell regressions from flaky and browser-specific failures.
- **Connect:** Jira/Xray, SonarQube and BrowserStack, each off until you enable it.

It runs locally over `stdio`, needs no configuration, and opens no network connection by default.

## Quick start

Requires Python 3.11 or later, or Docker.

```bash
pip install qa-mcp
qa-mcp --check-config
```

Then add the server to your MCP client's configuration:

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "qa-mcp"
    }
  }
}
```

With Docker, and a project mounted read-only so tools can read its reports:

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-v", "/path/to/project:/workspace:ro",
        "-e", "QA_MCP_WORKSPACE_DIR=/workspace",
        "atakanemree/qa-mcp:latest"
      ]
    }
  }
}
```

Try asking your assistant:

> Generate test cases from `docs/openapi.yaml` and list what the document leaves undefined.

> Compare `monday.xml`, `tuesday.xml` and `today.xml`. What regressed, and what is only flaky?

> Which five devices should we test on, given this usage data?

## Tools

### Tools — always available

Read-only, and never on the network.

**Test cases**

| Tool | Purpose |
|---|---|
| `testcase_generate` | Generate cases from a feature description and acceptance criteria |
| `testcase_from_openapi` | Derive API cases from OpenAPI 3.x or Swagger 2.0, and list what the document leaves undefined |
| `testcase_mobile` | Generate cases for mobile risks: interruptions, updates, permissions, offline use |
| `testcase_lint` | Score a case against the standard and explain each finding |
| `testcase_lint_batch` | Score a collection and summarize the findings |
| `testcase_normalize` | Convert Gherkin, Markdown, JSON or plain text to the standard |
| `testcase_find_duplicates` | Find cases that say the same thing in different words |
| `testcase_export` | Export to Gherkin, CSV, Markdown, or pytest, Playwright and Appium skeletons |

**Test data and devices**

| Tool | Purpose |
|---|---|
| `testdata_boundary` | Compute boundary and invalid values from field constraints |
| `testdata_pairwise` | Cover every pair of values with a small set of combinations |
| `testdata_device_matrix` | Pick the fewest devices or browsers that represent your users |

**Suites and results**

| Tool | Purpose |
|---|---|
| `suite_compose` | Compose a smoke, sanity, regression, E2E, integration or performance suite |
| `suite_coverage_report` | Report requirement, module, risk and scenario coverage |
| `testrun_analyze` | Read JUnit XML or Playwright JSON: common causes, regressions, flaky and browser-specific failures |

**Xray conversion**

| Tool | Purpose |
|---|---|
| `testcase_to_xray` | Convert a case to an Xray payload |
| `testcase_to_xray_batch` | Convert many cases to Xray payloads |
| `xray_get_mapping_template` | Return the field mapping template |

### Tools — published once an integration is enabled

**Jira/Xray** — `QA_MCP_XRAY_ENABLED`

| Tool | Purpose |
|---|---|
| `xray_verify_connection` | Verify the credentials and the account they belong to |
| `xray_get_test` | Fetch one Xray test |
| `xray_search_tests` | Search tests with JQL |
| `xray_create_test` | **Write.** Create a test, including its steps |
| `xray_import_results` | **Write.** Import a JUnit report as a Test Execution; Xray creates a Test for each result it cannot match |

The two write tools also require `QA_MCP_ENABLE_WRITE_TOOLS`.

**SonarQube** — `QA_MCP_SONAR_ENABLED`

| Tool | Purpose |
|---|---|
| `sonar_verify_connection` | Verify the token and project access |
| `sonar_quality_gate` | Quality gate status and failed conditions |
| `sonar_search_issues` | List open issues |
| `sonar_coverage_gaps` | Files with the most uncovered lines |

**BrowserStack** — `QA_MCP_BROWSERSTACK_ENABLED`

| Tool | Purpose |
|---|---|
| `browserstack_list_builds` | List recent Automate or App Automate builds |
| `browserstack_analyze_build` | Show which tests fail everywhere and which only on some devices |

<details>
<summary>Prompts and resources</summary>

| Prompt | Purpose |
|---|---|
| `create-manual-test` | Write a structured manual test |
| `select-smoke-tests` | Choose a smoke suite |
| `generate-negative-scenarios` | Find negative and edge cases |
| `review-test-coverage` | Look for coverage gaps |
| `triage-test-failures` | Separate product bugs from flaky tests and environment problems |
| `design-api-tests` | Add business rules to OpenAPI-derived tests |

| Resource | Content |
|---|---|
| `qa://standards/testcase/v1` | Test case standard |
| `qa://checklists/lint-rules/v1` | Lint rules and scoring |
| `qa://mappings/xray/v1` | Xray field mapping |
| `qa://examples/{quality}` | Examples: `good` or `bad` |

</details>

## Works alongside

QA-MCP does not drive browsers or devices. Run it next to a server that does:

| Task | Use |
|---|---|
| Decide what to test, review cases, explain results | QA-MCP |
| Drive a browser | [Playwright MCP](https://github.com/microsoft/playwright-mcp) |
| Drive a phone or emulator | [Appium MCP](https://github.com/appium/appium-mcp) |
| Run sessions on real devices in the cloud | [BrowserStack MCP](https://github.com/browserstack/mcp-server) |
| Browse SonarQube rules and hotspots | [SonarQube MCP](https://github.com/SonarSource/sonarqube-mcp-server) |

## Configuration

Everything is set through environment variables. An MCP client usually does not pass your shell's environment on, so put them in the `env` block of its configuration.

| Variable | Default | Description |
|---|---|---|
| `QA_MCP_WORKSPACE_DIR` | — | The one directory tools may read reports and specifications from |
| `QA_MCP_LINT_MINIMUM_SCORE` | `60` | Score a test case needs to pass |
| `QA_MCP_LOG_LEVEL` | `INFO` | Log level; logs go to stderr |
| `QA_MCP_AUDIT_LOG_ENABLED` | `true` | Log each tool call with argument names, never values |
| `QA_MCP_XRAY_ENABLED` | `false` | Connect to Jira/Xray |
| `QA_MCP_SONAR_ENABLED` | `false` | Connect to SonarQube |
| `QA_MCP_BROWSERSTACK_ENABLED` | `false` | Connect to BrowserStack |
| `QA_MCP_ENABLE_WRITE_TOOLS` | `false` | Publish the two tools that write to Jira |

Credentials for each integration are covered in the [setup guide](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/ENTERPRISE-SETUP.md), and every variable is listed in [`.env.example`](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/.env.example).

## Security

- **Network:** closed until an integration is enabled. An incomplete configuration stops the server at startup.
- **Credentials:** never logged or returned in a tool result.
- **Files:** no access until `QA_MCP_WORKSPACE_DIR` is set, and then read-only inside that directory. Symlinks that lead out of it are refused.
- **Writes:** only to Jira, only when enabled, and marked so that clients can ask for approval.

## Migrating from 1.x

| Change | Action |
|---|---|
| Requires the mcp 2.x SDK | None; `pip install --upgrade qa-mcp` installs it and clients are unaffected |
| Settings are prefixed with `QA_MCP_` | None; the 1.x names still work |
| Dotted tool names such as `testcase.lint` are off | Set `QA_MCP_LEGACY_TOOL_ALIASES=true` if an old client needs them |
| `ENABLE_WRITE_TOOLS` now has an effect | Leave it off unless QA-MCP should write to Jira |

## Documentation

| Document | Content |
|---|---|
| [USAGE.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/USAGE.md) | Request examples for every tool |
| [docs/ENTERPRISE-SETUP.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/ENTERPRISE-SETUP.md) | Jira/Xray, SonarQube, BrowserStack and file access |
| [docs/CI-CD.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/CI-CD.md) | Jenkins and SonarQube analysis |
| [docs/PUBLISHING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/PUBLISHING.md) | Release process |
| [CONTRIBUTING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CONTRIBUTING.md) | Development setup |
| [CHANGELOG.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CHANGELOG.md) | Release history |

## Roadmap

- **Done in v2:** typed results, Jira/Xray, SonarQube and BrowserStack integrations, OpenAPI, mobile and test run analysis.
- **Next:** Xray test sets and test plans; choosing tests from changed files.
- **Later:** more test management systems; an optional network transport.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CONTRIBUTING.md) for the development setup.

## License

[MIT](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/LICENSE) © Atakan Emre
