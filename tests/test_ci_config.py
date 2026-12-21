"""Consistency checks across the CI/CD configuration files.

The Jenkins pipeline, the Makefile and the SonarQube configuration reference
each other by string. Nothing else catches it when one of them drifts - a
renamed Make target or a moved report path only shows up as a red build - so
those references are asserted here.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
JENKINSFILE = REPO_ROOT / "Jenkinsfile"
MAKEFILE = REPO_ROOT / "Makefile"
SONAR_PROPERTIES = REPO_ROOT / "sonar-project.properties"
PYPROJECT = REPO_ROOT / "pyproject.toml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"

CI_FILES = (JENKINSFILE, MAKEFILE, SONAR_PROPERTIES, ENV_EXAMPLE)

# These assert properties of the repository, not of the installed package, so
# they are meaningless where the source tree is absent - the development Docker
# image, for instance, copies only `src/` and `tests/`. Skip only when none of
# the files are there: a checkout missing just one of them is a real defect and
# must still fail.
pytestmark = pytest.mark.skipif(
    not any(path.exists() for path in CI_FILES),
    reason="not a source checkout - CI configuration files are not present",
)


def _makefile_targets() -> set[str]:
    """Target names declared in the Makefile."""
    return {
        match.group(1)
        for match in re.finditer(r"^([a-zA-Z0-9_-]+):", MAKEFILE.read_text(encoding="utf-8"), re.M)
    }


def _sonar_settings() -> dict[str, str]:
    """Parse sonar-project.properties, joining backslash continuations."""
    text = SONAR_PROPERTIES.read_text(encoding="utf-8").replace("\\\n", "")
    settings: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        settings[key.strip()] = value.strip()
    return settings


class TestFilesExist:
    def test_ci_configuration_is_present(self):
        for path in (JENKINSFILE, MAKEFILE, SONAR_PROPERTIES):
            assert path.is_file(), f"{path.name} is missing"


class TestJenkinsfile:
    """The pipeline may only call targets the Makefile actually defines."""

    def test_every_make_target_invoked_exists(self):
        invoked = set(
            re.findall(r"make\s+([a-zA-Z0-9_-]+)", JENKINSFILE.read_text(encoding="utf-8"))
        )
        assert invoked, "the pipeline no longer delegates to the Makefile"

        missing = invoked - _makefile_targets()
        assert not missing, f"Jenkinsfile calls undefined Make target(s): {sorted(missing)}"

    def test_declares_the_expected_stages(self):
        text = JENKINSFILE.read_text(encoding="utf-8")
        for stage in (
            "Environment",
            "Static Analysis",
            "Tests",
            "Security",
            "SonarQube Analysis",
            "Quality Gate",
            "Package",
        ):
            assert f"stage('{stage}')" in text, f"missing stage: {stage}"

    def test_quality_gate_aborts_the_build(self):
        """A quality gate that does not fail the build is decorative."""
        text = JENKINSFILE.read_text(encoding="utf-8")
        assert "waitForQualityGate abortPipeline: true" in text

    def test_configurable_names_are_parameters_not_literals(self):
        """An organisation must be able to run this without editing the file."""
        text = JENKINSFILE.read_text(encoding="utf-8")

        for parameter in (
            "SONARQUBE_ENV",
            "SONAR_SCANNER_TOOL",
            "SONAR_PROJECT_KEY",
            "PYTHON",
            "DOCKER_REGISTRY",
            "DOCKER_CREDENTIALS_ID",
        ):
            assert f"name: '{parameter}'" in text, f"{parameter} is not a build parameter"
            assert f"params.{parameter}" in text, f"{parameter} is declared but never used"

    def test_image_publishing_is_opt_in(self):
        """A build must not push to a registry unless asked to."""
        text = JENKINSFILE.read_text(encoding="utf-8")
        assert "name: 'PUBLISH_IMAGE'" in text
        assert "defaultValue: false" in text
        assert "params.PUBLISH_IMAGE" in text

    def test_junit_results_are_published(self):
        text = JENKINSFILE.read_text(encoding="utf-8")
        assert "junit allowEmptyResults: false" in text
        assert "junit.xml" in text


class TestSonarConfiguration:
    """Sonar must point at reports the build actually writes."""

    @pytest.mark.parametrize(
        "setting",
        [
            "sonar.python.coverage.reportPaths",
            "sonar.junit.reportPaths",
            "sonar.python.ruff.reportPaths",
            "sonar.python.mypy.reportPaths",
            "sonar.python.bandit.reportPaths",
        ],
    )
    def test_report_path_is_produced_by_the_makefile(self, setting):
        settings = _sonar_settings()
        assert setting in settings, f"{setting} is not configured"

        report_path = settings[setting]
        assert report_path.startswith("reports/"), report_path

        filename = Path(report_path).name
        makefile = MAKEFILE.read_text(encoding="utf-8")
        assert filename in makefile, f"nothing in the Makefile writes {report_path}"

    def test_sources_and_tests_directories_exist(self):
        settings = _sonar_settings()
        assert (REPO_ROOT / settings["sonar.sources"]).is_dir()
        assert (REPO_ROOT / settings["sonar.tests"]).is_dir()

    def test_project_key_matches_the_package_name(self):
        settings = _sonar_settings()
        assert settings["sonar.projectKey"] == "qa-mcp"

    def test_python_version_covers_the_supported_interpreters(self):
        """Sonar must analyse the same versions the package claims to support."""
        settings = _sonar_settings()
        declared = {v.strip() for v in settings["sonar.python.version"].split(",")}

        pyproject = PYPROJECT.read_text(encoding="utf-8")
        classifiers = set(re.findall(r"Programming Language :: Python :: (\d+\.\d+)", pyproject))

        assert declared == classifiers, (
            f"sonar.python.version {sorted(declared)} != classifiers {sorted(classifiers)}"
        )

    def test_coverage_excludes_the_test_tree(self):
        settings = _sonar_settings()
        assert "tests/**" in settings["sonar.coverage.exclusions"]


class TestMakefile:
    """Targets the pipeline and the contributor docs rely on."""

    @pytest.mark.parametrize(
        "target",
        [
            "install",
            "install-ci",
            "lint",
            "format-check",
            "typecheck",
            "test",
            "security",
            "audit",
            "build",
            "sonar",
            "check-config",
            "ci",
            "clean",
        ],
    )
    def test_target_is_defined(self, target):
        assert target in _makefile_targets()

    def test_ci_target_chains_the_gates(self):
        makefile = MAKEFILE.read_text(encoding="utf-8")
        match = re.search(r"^ci:\s*(.+?)(?:\s*##.*)?$", makefile, re.M)
        assert match, "no `ci` target"

        prerequisites = match.group(1).split()
        for required in ("quality", "test", "security"):
            assert required in prerequisites, f"`make ci` does not run {required}"

    def test_ci_extra_provides_the_analysis_tools(self):
        """`make install-ci` installs the `ci` extra; it must carry the tools."""
        pyproject = PYPROJECT.read_text(encoding="utf-8")
        ci_extra = re.search(r"^ci = \[(.*?)\]", pyproject, re.S | re.M)
        assert ci_extra, "pyproject has no `ci` optional-dependency group"

        for tool in ("bandit", "pip-audit", "build"):
            assert tool in ci_extra.group(1), f"`ci` extra is missing {tool}"


class TestDocumentationLinks:
    """Relative links in the top-level docs must resolve."""

    @pytest.mark.parametrize("document", ["README.md", "CONTRIBUTING.md", "docs/CI-CD.md"])
    def test_relative_links_point_at_existing_files(self, document):
        text = (REPO_ROOT / document).read_text(encoding="utf-8")
        base = (REPO_ROOT / document).parent

        broken = [
            target
            for target in set(re.findall(r"\]\((?!https?:|mailto:)([^)#]+)\)", text))
            if not (base / target).exists()
        ]
        assert not broken, f"{document} has broken links: {sorted(broken)}"

    def test_readme_does_not_link_through_a_search_engine(self):
        """Regression: doc links were `google.com/search?q=USAGE.md`."""
        assert "google.com/search" not in (REPO_ROOT / "README.md").read_text(encoding="utf-8")


class TestVersionConsistency:
    """One version number, repeated in six places."""

    @staticmethod
    def _package_version() -> str:
        import qa_mcp

        return qa_mcp.__version__

    def test_pyproject_matches_the_package(self):
        pyproject = PYPROJECT.read_text(encoding="utf-8")
        declared = re.search(r'^version = "([^"]+)"', pyproject, re.M)
        assert declared and declared.group(1) == self._package_version()

    @pytest.mark.parametrize(
        ("document", "pattern"),
        [
            ("Dockerfile", r'org\.opencontainers\.image\.version="([^"]+)"'),
            ("docker-compose.yml", r"qa-mcp:\$\{VERSION:-([^}]+)\}"),
            ("DOCKERHUB.md", r"\| `([\d.]+)` \| Current stable release \|"),
        ],
    )
    def test_release_metadata_matches_the_package(self, document, pattern):
        text = (REPO_ROOT / document).read_text(encoding="utf-8")
        found = {m.group(1) for m in re.finditer(pattern, text)}

        assert found, f"no version found in {document}"
        assert found == {self._package_version()}, f"{document} declares {sorted(found)}"

    def test_changelog_documents_the_current_version(self):
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.M)

        assert released, "the changelog lists no releases"
        assert released[0] == self._package_version(), (
            f"newest changelog entry is {released[0]}, package is {self._package_version()}"
        )


class TestSettingsDocumentation:
    """`.env.example` is the contract an organisation reads; keep it honest."""

    def test_every_setting_is_documented(self):
        """A setting nobody can discover may as well not exist."""
        from qa_mcp.config import (
            BrowserStackSettings,
            LintSettings,
            Settings,
            SonarSettings,
            XraySettings,
        )

        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        documented = set(re.findall(r"^#?\s*(QA_MCP_[A-Z_]+)=", text, re.M))

        declared = set()
        for model, prefix in (
            (Settings, "QA_MCP_"),
            (LintSettings, "QA_MCP_LINT_"),
            (XraySettings, "QA_MCP_XRAY_"),
            (SonarSettings, "QA_MCP_SONAR_"),
            (BrowserStackSettings, "QA_MCP_BROWSERSTACK_"),
        ):
            for name in model.model_fields:
                if name in ("lint", "xray", "sonar", "browserstack"):
                    continue
                declared.add(prefix + name.upper())

        assert not declared - documented, f"undocumented settings: {sorted(declared - documented)}"
        assert not documented - declared, f"documented but unknown: {sorted(documented - declared)}"

    def test_the_example_stays_offline_by_default(self):
        """Copying the file must not switch on a tenant or write access."""
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        assert "QA_MCP_XRAY_ENABLED=false" in text
        assert "QA_MCP_SONAR_ENABLED=false" in text
        assert "QA_MCP_BROWSERSTACK_ENABLED=false" in text
        assert "QA_MCP_ENABLE_WRITE_TOOLS=false" in text


class TestReadmeAccuracy:
    """The README is the first thing anyone reads; keep it true.

    Every claim asserted here has been wrong at some point: a tool list that
    lagged the code, an environment table naming variables that no longer
    existed, and a roadmap promising an integration that had already shipped.
    """

    README = REPO_ROOT / "README.md"

    @staticmethod
    def _text() -> str:
        return TestReadmeAccuracy.README.read_text(encoding="utf-8")

    def test_it_announces_the_major_version(self):
        assert self._text().startswith("# QA-MCP v2")

    async def test_every_tool_is_documented(self):
        """Including the ones only a configured deployment exposes."""
        import os

        from qa_mcp.config import Settings
        from qa_mcp.server import mcp, register_optional_tools

        tenant = {
            "QA_MCP_XRAY_ENABLED": "true",
            "QA_MCP_XRAY_BASE_URL": "https://example.invalid",
            "QA_MCP_XRAY_API_TOKEN": "t",
            "QA_MCP_ENABLE_WRITE_TOOLS": "true",
            "QA_MCP_SONAR_ENABLED": "true",
            "QA_MCP_SONAR_BASE_URL": "https://example.invalid",
            "QA_MCP_SONAR_TOKEN": "t",
            "QA_MCP_BROWSERSTACK_ENABLED": "true",
            "QA_MCP_BROWSERSTACK_USERNAME": "u",
            "QA_MCP_BROWSERSTACK_ACCESS_KEY": "k",
        }
        before = {tool.name for tool in mcp._tool_manager.list_tools()}
        os.environ.update(tenant)
        try:
            register_optional_tools(Settings())
            names = {tool.name for tool in await mcp.list_tools()}
        finally:
            # The server is a module-level singleton; leave it as it was found.
            for name in {t.name for t in mcp._tool_manager.list_tools()} - before:
                mcp.remove_tool(name)
            for key in tenant:
                os.environ.pop(key, None)

        documented = set(
            re.findall(
                r"\| `(testcase_[a-z_]+|suite_[a-z_]+|xray_[a-z_]+|sonar_[a-z_]+|testdata_[a-z_]+|testrun_[a-z_]+|browserstack_[a-z_]+)`",
                self._text(),
            )
        )
        assert not names - documented, f"undocumented tools: {sorted(names - documented)}"
        assert not documented - names, f"documented but absent: {sorted(documented - names)}"

    def test_the_turkish_readme_lists_the_same_tools_and_settings(self):
        turkish = (REPO_ROOT / "README.tr.md").read_text(encoding="utf-8")
        for pattern in (r"^\| `([a-z]+_[a-z_]+)`", r"^\| `(QA_MCP_[A-Z_]+)`"):
            assert re.findall(pattern, turkish, re.M) == re.findall(pattern, self._text(), re.M)

    def test_conditional_tools_are_not_listed_as_always_available(self):
        """Promising a Jira tool to someone with no tenant is a support ticket."""
        text = self._text()
        always_on_section = text.split("### Tools — published once")[0]

        for conditional in (
            "xray_verify_connection",
            "xray_get_test",
            "xray_search_tests",
            "xray_create_test",
            "xray_import_results",
            "sonar_quality_gate",
            "sonar_coverage_gaps",
            "browserstack_analyze_build",
        ):
            assert f"| `{conditional}`" not in always_on_section, (
                f"{conditional} is listed as always available"
            )

    def test_environment_variables_named_in_the_readme_exist(self):
        from qa_mcp.config import (
            BrowserStackSettings,
            LintSettings,
            Settings,
            SonarSettings,
            XraySettings,
        )

        declared = set()
        for model, prefix in (
            (Settings, "QA_MCP_"),
            (LintSettings, "QA_MCP_LINT_"),
            (XraySettings, "QA_MCP_XRAY_"),
            (SonarSettings, "QA_MCP_SONAR_"),
            (BrowserStackSettings, "QA_MCP_BROWSERSTACK_"),
        ):
            for name in model.model_fields:
                if name not in ("lint", "xray", "sonar", "browserstack"):
                    declared.add(prefix + name.upper())

        text = self._text()
        mentioned = set(re.findall(r"`(QA_MCP_[A-Z_]+)`", text)) | set(
            re.findall(r'"(QA_MCP_[A-Z_]+)"', text)
        )
        assert mentioned, "the README documents no configuration at all"
        assert not mentioned - declared, (
            f"README names unknown settings: {sorted(mentioned - declared)}"
        )

    def test_it_explains_how_to_upgrade_from_1x(self):
        text = self._text()
        assert "Migrating from 1.x" in text
        assert "QA_MCP_LEGACY_TOOL_ALIASES" in text

    def test_the_roadmap_does_not_promise_shipped_work(self):
        """Phase 3 listed the Jira integration as planned after it had shipped."""
        text = self._text()
        assert "Done in v2" in text
        assert "Phase 3 (Planned)" not in text


class TestDependencyPins:
    """Guard the dependency floors against accidental version tracking."""

    @staticmethod
    def _dependencies() -> list[str]:
        pyproject = PYPROJECT.read_text(encoding="utf-8")
        block = re.search(r"^dependencies = \[(.*?)\]", pyproject, re.S | re.M)
        assert block, "pyproject declares no dependencies"
        return re.findall(r'"([^"]+)"', block.group(1))

    def test_no_dependency_floor_tracks_our_own_version(self):
        """Regression: a blanket search-and-replace during a release bump turned
        `pydantic>=2.0.0` into `pydantic>=2.1.0`, tightening a pin nobody chose.

        A dependency bound that happens to equal this package's version is
        almost always that accident. Use `make bump`, which edits anchored
        version lines only. If a pin genuinely needs this value, update this
        test deliberately.
        """
        import qa_mcp

        version = qa_mcp.__version__
        # Chosen, not bumped: 2.2.0 is the first mcp 2.x without known CVEs.
        deliberate = {"mcp>=2.2.0,<3.0.0"}
        offenders = [d for d in self._dependencies() if version in d and d not in deliberate]

        assert not offenders, (
            f"dependency pin(s) carrying the package version {version}: {offenders}"
        )

    def test_the_mcp_floor_is_not_raised_by_a_release(self):
        """The SDK floor moves when the SDK requires it, not when we release."""
        mcp_pins = [d for d in self._dependencies() if d.startswith("mcp")]
        assert mcp_pins, "the mcp dependency disappeared"
        assert "<3.0.0" in mcp_pins[0], mcp_pins

    def test_the_lock_file_satisfies_the_mcp_floor(self):
        """Regression: uv.lock kept mcp 1.26.0 through the whole 2.x migration,
        so a locked install got an SDK the server cannot even import.
        """
        lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
        locked = re.search(r'^name = "mcp"\nversion = "([\d.]+)', lock, re.M)
        pin = next(d for d in self._dependencies() if d.startswith("mcp"))
        floor = re.search(r">=([\d.]+)", pin)
        assert locked and floor

        def parts(version: str) -> tuple[int, ...]:
            return tuple(int(p) for p in version.split("."))

        assert parts(locked.group(1)) >= parts(floor.group(1)), "run `uv lock --upgrade`"

    def test_release_runbook_points_at_the_bump_script(self):
        runbook = (REPO_ROOT / "docs/PUBLISHING.md").read_text(encoding="utf-8")
        assert "make bump" in runbook
        assert (REPO_ROOT / "scripts/bump_version.py").is_file()
