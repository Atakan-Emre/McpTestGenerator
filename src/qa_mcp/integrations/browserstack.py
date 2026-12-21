"""
BrowserStack client.

Reads finished Automate and App Automate builds to answer one question the
dashboard makes you click through: did a test fail everywhere, or only on some
devices? Starting sessions and driving devices is left to BrowserStack's own
MCP server.

Every request is a GET. Credentials never appear in output, and neither do the
``public_url``, video and log links of a session, which open without a login.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from types import TracebackType
from typing import Any

import httpx

from qa_mcp.config import Settings, get_settings
from qa_mcp.core.errors import QAError
from qa_mcp.integrations.transport import build_transport

PAGE_SIZE = 100
MAX_SESSIONS = 1000

_REGIONS = {"us": "", "eu": "-eu-only", "uk": "-euw2-only", "in": "-aps-only", "au": "-apse-only"}
_PRODUCT_PATHS = {"automate": "automate", "app_automate": "app-automate"}

_FAILED = {"failed", "error", "timeout"}

_STATUS_HINTS = {
    401: "Kimlik doğrulama başarısız. QA_MCP_BROWSERSTACK_USERNAME ve "
    "QA_MCP_BROWSERSTACK_ACCESS_KEY değerlerini kontrol edin.",
    403: "Hesabın bu ürüne erişimi yok; BrowserStack planınızı kontrol edin.",
    404: "Kayıt bulunamadı. build_id ve product değerlerini, veri başka bölgedeyse "
    "QA_MCP_BROWSERSTACK_REGION ayarını kontrol edin.",
    429: "BrowserStack hız sınırı uygulandı. Daha sonra tekrar deneyin.",
}


class BrowserStackError(QAError, RuntimeError):
    """A BrowserStack request failed. Carries no credential."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class BrowserStackClient:
    """Thin, synchronous, read-only client for the build and session lists."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        config = self.settings.browserstack
        if not (config.is_configured and config.username and config.access_key):
            raise BrowserStackError(
                "BrowserStack yapılandırılmamış. QA_MCP_BROWSERSTACK_ENABLED=true ile birlikte "
                "QA_MCP_BROWSERSTACK_USERNAME ve QA_MCP_BROWSERSTACK_ACCESS_KEY ayarlayın."
            )
        self._client = httpx.Client(
            auth=(config.username, config.access_key.get_secret_value()),
            headers={"Accept": "application/json"},
            timeout=config.timeout_seconds,
            verify=config.verify_tls,
            transport=transport
            or build_transport(
                self._url("automate", ""), retries=config.max_retries, verify=config.verify_tls
            ),
        )

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> BrowserStackClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- internals ---------------------------------------------------------

    def _url(self, product: str, path: str) -> str:
        region = self.settings.browserstack.region
        # App Automate has a host of its own, but only in the default region.
        suffix = "-cloud" if product == "app_automate" and region == "us" else _REGIONS[region]
        return f"https://api{suffix}.browserstack.com/{_PRODUCT_PATHS[product]}/{path}"

    def _list(self, product: str, path: str, wrapper: str, limit: int, offset: int = 0) -> list:
        """GET one page and unwrap its ``[{wrapper: {...}}, ...]`` items."""
        try:
            response = self._client.get(
                self._url(product, path), params={"limit": limit, "offset": offset}
            )
        except httpx.TimeoutException as exc:
            raise BrowserStackError(
                f"BrowserStack {self.settings.browserstack.timeout_seconds}s içinde yanıt vermedi. "
                "QA_MCP_BROWSERSTACK_TIMEOUT_SECONDS değerini artırmayı deneyin."
            ) from exc
        except httpx.HTTPError as exc:
            raise BrowserStackError(f"BrowserStack'e bağlanılamadı: {exc}") from exc

        if not response.is_success:
            hint = _STATUS_HINTS.get(response.status_code, "")
            raise BrowserStackError(
                f"BrowserStack GET /{path} -> HTTP {response.status_code}. {hint}".strip(),
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, list):
            raise BrowserStackError("BrowserStack beklenmeyen bir yanıt döndü.")
        return [
            item[wrapper]
            for item in payload
            if isinstance(item, dict) and isinstance(item.get(wrapper), dict)
        ]

    # -- operations --------------------------------------------------------

    def list_builds(self, product: str = "automate", max_results: int = 10) -> dict[str, Any]:
        """The most recent builds, newest first."""
        builds = self._list(
            product, "builds.json", "automation_build", max(1, min(max_results, PAGE_SIZE))
        )
        return {
            "product": product,
            "builds": [
                {
                    "build_id": build.get("hashed_id"),
                    "name": build.get("name"),
                    "status": build.get("status"),
                    "duration_seconds": build.get("duration"),
                }
                for build in builds
            ],
        }

    def analyze_build(
        self, build_id: str, product: str = "automate", max_items: int = 20
    ) -> dict[str, Any]:
        """Failures of a build, split by whether they depend on the device."""
        # The id goes into the path, so nothing that could change it is let in.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", build_id):
            raise BrowserStackError(
                "Geçersiz build_id; browserstack_list_builds çıktısını kullanın."
            )

        sessions: list[dict[str, Any]] = []
        while len(sessions) < MAX_SESSIONS:
            page = self._list(
                product,
                f"builds/{build_id}/sessions.json",
                "automation_session",
                PAGE_SIZE,
                len(sessions),
            )
            sessions += page
            if len(page) < PAGE_SIZE:
                break
        return {
            "build_id": build_id,
            "product": product,
            **_analyze(sessions, max(1, max_items)),
            "sessions_truncated": len(sessions) >= MAX_SESSIONS,
        }


def _environment(session: dict[str, Any]) -> str:
    """A label such as 'Google Pixel 8 (android 14.0)' or 'chrome 120.0 (Windows 11)'."""
    system = " ".join(str(session[k]) for k in ("os", "os_version") if session.get(k))
    subject = session.get("device") or " ".join(
        str(session[k]) for k in ("browser", "browser_version") if session.get(k)
    )
    return f"{subject} ({system})" if subject and system else str(subject or system or "?")


def _result(session: dict[str, Any]) -> str:
    status = str(session.get("status") or "").lower()
    return "failed" if status in _FAILED else "passed" if status == "passed" else "unmarked"


def _analyze(sessions: list[dict[str, Any]], max_items: int) -> dict[str, Any]:
    by_test: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    by_environment: dict[str, Counter[str]] = defaultdict(Counter)
    reasons: dict[str, str] = {}
    totals: Counter[str] = Counter()
    unnamed = 0
    for index, session in enumerate(sessions, start=1):
        name = str(session.get("name") or "")
        if not name:
            # Sharing one label would compare unrelated tests with each other.
            unnamed += 1
            name = f"(adsız oturum {session.get('hashed_id') or index})"
        environment, result = _environment(session), _result(session)
        totals[result] += 1
        by_environment[environment][result] += 1
        by_test[name][environment].add(result)
        if result == "failed" and session.get("reason"):
            reasons.setdefault(name, str(session["reason"])[:300])

    failures: list[dict[str, Any]] = []
    for name, environments in by_test.items():
        failing = sorted(e for e, seen in environments.items() if "failed" in seen)
        if not failing:
            continue
        passing = sorted(e for e, seen in environments.items() if seen == {"passed"})
        if any("passed" in environments[e] for e in failing):
            scope = "unstable"
        elif passing:
            scope = "environment_specific"
        elif len(environments) == 1:
            scope = "single_environment"
        elif len(failing) == len(environments):
            scope = "everywhere"
        else:
            scope = "inconclusive"
        failures.append(
            {
                "test": name,
                "scope": scope,
                "failing_in": failing,
                "passing_in": passing,
                "reason": reasons.get(name),
            }
        )
    failures.sort(key=lambda f: (-len(f["failing_in"]), f["test"]))

    recommendations = []
    scopes = Counter(f["scope"] for f in failures)
    if scopes["everywhere"]:
        recommendations.append(
            f"{scopes['everywhere']} test koştuğu tüm ortamlarda başarısız: önce ürün hatasını "
            "veya testin kendisini inceleyin."
        )
    if scopes["environment_specific"]:
        recommendations.append(
            f"{scopes['environment_specific']} test yalnızca bazı ortamlarda başarısız: cihaz, "
            "sürüm veya tarayıcı uyumluluğuna bakın."
        )
    if scopes["unstable"]:
        recommendations.append(
            f"{scopes['unstable']} test aynı ortamda hem geçmiş hem kalmış: flaky olabilir."
        )
    if unnamed:
        recommendations.append(
            f"{unnamed} oturumun adı yok; hangi testin hangi cihazda kaldığı karşılaştırılamıyor. "
            "Oturuma test adını verin."
        )
    if totals["unmarked"]:
        recommendations.append(
            f"{totals['unmarked']} oturumun sonucu işaretlenmemiş; BrowserStack bunları geçti "
            "saymaz. Test sonunda oturum durumunu passed/failed olarak ayarlayın."
        )
    return {
        "sessions": len(sessions),
        "passed": totals["passed"],
        "failed": totals["failed"],
        "unmarked": totals["unmarked"],
        "failures": failures[:max_items],
        "total_failures": len(failures),
        "environments": [
            {
                "environment": environment,
                "passed": counts["passed"],
                "failed": counts["failed"],
                "unmarked": counts["unmarked"],
            }
            for environment, counts in sorted(
                by_environment.items(), key=lambda item: (-item[1]["failed"], item[0])
            )
        ][:max_items],
        "recommendations": recommendations,
    }
