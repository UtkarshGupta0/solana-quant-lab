"""The only network boundary for public market data collection."""

from collections.abc import Callable, Collection, Mapping
from http.client import HTTPException
from typing import Protocol, Self
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from solana_quant.collect import DEFAULT_USER_AGENT


def encode_query(parameters: Mapping[str, str | int]) -> str:
    return urlencode(parameters)


class Response(Protocol):
    status: int

    def __enter__(self) -> Self: ...
    def __exit__(self, *args: object) -> None: ...
    def read(self) -> bytes: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpTransport:
    """Fetch HTTPS URLs on exactly the configured hosts, without redirects."""

    def __init__(
        self,
        allowed_hosts: Collection[str],
        opener: Callable[..., Response] | None = None,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self._user_agent = user_agent
        self._open = (
            opener if opener is not None else build_opener(ProxyHandler({}), _NoRedirect()).open
        )

    def request(self, method: str, url: str, *, timeout: float) -> tuple[int, bytes]:
        if method != "GET":
            raise ValueError("only GET is allowed")
        if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
            raise ValueError("URL contains whitespace or control characters")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in self._allowed_hosts
            or parsed.netloc.lower() not in {parsed.hostname, f"{parsed.hostname}:443"}
        ):
            raise ValueError("URL must use HTTPS on an allowed host")
        try:
            try:
                request = Request(url, method=method, headers={"User-Agent": self._user_agent})
                response = self._open(request, timeout=timeout)
            except HTTPError as error:
                with error:
                    return error.code, error.read()
            with response:
                return response.status, response.read()
        except HTTPException as error:
            raise OSError(str(error)) from error
