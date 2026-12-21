"""HTTP transport shared by the integrations."""

from __future__ import annotations

from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

import httpx


def build_transport(url: str, *, retries: int, verify: bool) -> httpx.HTTPTransport:
    """A retrying transport for one host that honours the environment's proxy.

    httpx reads HTTPS_PROXY and NO_PROXY only when it builds the transport
    itself, and offers connection retries only on one built by hand.
    """
    target = urlsplit(url)
    proxies = getproxies()
    proxy = proxies.get(target.scheme) or proxies.get("all")
    if proxy and "://" not in proxy:
        proxy = f"http://{proxy}"
    # SOCKS needs an extra package, so it is left out rather than failing here.
    usable = proxy and proxy.startswith(("http://", "https://"))
    if usable and not proxy_bypass(target.netloc.rpartition("@")[2]):
        return httpx.HTTPTransport(retries=retries, verify=verify, proxy=proxy)
    return httpx.HTTPTransport(retries=retries, verify=verify)
