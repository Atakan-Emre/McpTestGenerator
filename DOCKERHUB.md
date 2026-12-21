# QA-MCP

[![CI](https://github.com/Atakan-Emre/McpTestGenerator/workflows/CI/badge.svg)](https://github.com/Atakan-Emre/McpTestGenerator/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/qa-mcp.svg)](https://pypi.org/project/qa-mcp/)
[![Docker Pulls](https://img.shields.io/docker/pulls/atakanemree/qa-mcp.svg)](https://hub.docker.com/r/atakanemree/qa-mcp)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/LICENSE)

QA-MCP is a Model Context Protocol server for structured QA work. It helps MCP clients generate standardized test cases, lint them against a shared schema, analyze test runs, and connect to Jira/Xray, SonarQube and BrowserStack.

## Runtime Model

- Transport: `stdio` only
- Network ports: none exposed by the application runtime
- Intended usage: MCP client launches the container as a subprocess

Current container images do not provide an active HTTP server mode.

## Quick Start

```bash
# Pull the latest published image
docker pull atakanemree/qa-mcp:latest

# Verify the packaged CLI
docker run --rm atakanemree/qa-mcp:latest --version

# Run the MCP server in stdio mode
docker run --rm -i atakanemree/qa-mcp:latest
```

## MCP Client Configuration

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "docker",
      "args": ["run", "--rm", "-i", "atakanemree/qa-mcp:latest"]
    }
  }
}
```

## Tools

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
| `testdata_boundary` | Compute boundary and invalid values from field constraints |
| `testdata_pairwise` | Cover every pair of values with a small set of combinations |
| `testdata_device_matrix` | Pick the fewest devices or browsers that represent your users |
| `suite_compose` | Compose a smoke, sanity, regression, E2E, integration or performance suite |
| `suite_coverage_report` | Report requirement, module, risk and scenario coverage |
| `testrun_analyze` | Read JUnit XML or Playwright JSON: common causes, regressions, flaky and browser-specific failures |
| `testcase_to_xray` | Convert a case to an Xray payload |
| `testcase_to_xray_batch` | Convert many cases to Xray payloads |
| `xray_get_mapping_template` | Return the field mapping template |
| `xray_verify_connection` | Verify the credentials and the account they belong to |
| `xray_get_test` | Fetch one Xray test |
| `xray_search_tests` | Search tests with JQL |
| `xray_create_test` | **Write.** Create a test, including its steps |
| `xray_import_results` | **Write.** Import a JUnit report as a Test Execution; Xray creates a Test for each result it cannot match |
| `sonar_verify_connection` | Verify the token and project access |
| `sonar_quality_gate` | Quality gate status and failed conditions |
| `sonar_search_issues` | List open issues |
| `sonar_coverage_gaps` | Files with the most uncovered lines |
| `browserstack_list_builds` | List recent Automate or App Automate builds |
| `browserstack_analyze_build` | Show which tests fail everywhere and which only on some devices |

The `xray_*` tools other than the mapping template, `sonar_*` and `browserstack_*` appear only once their integration is enabled.

## Effective Runtime Configuration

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

To let tools read a project's reports, mount it read-only:

```bash
docker run -i --rm -v "$PWD:/workspace:ro" \
  -e QA_MCP_WORKSPACE_DIR=/workspace atakanemree/qa-mcp:latest
```

## Published Tags

| Tag | Meaning |
|-----|---------|
| `latest` | Most recent stable image |
| `2.2.1` | Current stable release |
| `2.2` | Major/minor convenience tag |
| `2` | Major convenience tag |

## Security Posture

- Runs as non-root user in the production image
- Uses `stdio` as the primary transport
- Opens no network connection until an integration is enabled
- Writes to Jira only when `QA_MCP_ENABLE_WRITE_TOOLS` is set

## Documentation

- GitHub repository: [Atakan-Emre/McpTestGenerator](https://github.com/Atakan-Emre/McpTestGenerator)
- README: [README.md](https://github.com/Atakan-Emre/McpTestGenerator#readme)
- Usage guide: [USAGE.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/USAGE.md)
- PyPI package: [qa-mcp](https://pypi.org/project/qa-mcp/)

## Maintainer

Atakan Emre
GitHub: [@Atakan-Emre](https://github.com/Atakan-Emre)
