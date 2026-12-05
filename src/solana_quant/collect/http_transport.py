"""The only network boundary for public market data collection."""

import json
from collections.abc import Callable, Collection, Mapping
from http.client import HTTPException
from typing import Protocol, Self
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from solana_quant.collect import DEFAULT_USER_AGENT, reject_json_constant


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
        api_key: str | None = None,
    ) -> None:
        self._allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self._user_agent = user_agent
        self._api_key = api_key
        self._open = (
            opener if opener is not None else build_opener(ProxyHandler({}), _NoRedirect()).open
        )

    def request(
        self, method: str, url: str, *, timeout: float,
        body: bytes | None = None, content_type: str | None = None,
    ) -> tuple[int, bytes]:
        if method not in ("GET", "POST"):
            raise ValueError("only GET and POST are allowed")
        if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
            raise ValueError("URL contains whitespace or control characters")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in self._allowed_hosts
            or parsed.netloc.lower() not in {parsed.hostname, f"{parsed.hostname}:443"}
        ):
            raise ValueError("URL must use HTTPS on an allowed host")
        headers = {"User-Agent": self._user_agent}
        if method == "POST":
            if not isinstance(body, bytes) or content_type != "application/json":
                raise ValueError("POST requires a JSON body and Content-Type: application/json")
            try:
                json.loads(body.decode("utf-8"), parse_constant=reject_json_constant)
            except (ValueError, RecursionError) as error:
                raise ValueError("POST requires valid UTF-8 JSON") from error
            headers["Content-Type"] = content_type
        elif body is not None or content_type is not None:
            raise ValueError("GET does not accept a body or Content-Type")

        if self._api_key is not None and ("?" in url or "#" in url):
            raise ValueError("Authenticated request URL must omit the query and fragment")

        try:
            query = urlencode({"api-key": self._api_key}) if self._api_key is not None else ""
            try:
                request = Request(f"{url}?{query}" if query else url, data=body, method=method, headers=headers)
                response = self._open(request, timeout=timeout)
            except HTTPError as error:
                with error:
                    status, response_body = error.code, error.read()
            else:
                with response:
                    status, response_body = response.status, response.read()

            if self._api_key is not None:
                # An upstream error page can echo the authenticated request URL.
                key_forms = (self._api_key, query.partition("=")[2], json.dumps(self._api_key)[1:-1])
                if any(key.encode() in response_body for key in key_forms):
                    raise OSError("Response contained the API credential")
            return status, response_body
        except Exception as error:
            if self._api_key is None:
                if isinstance(error, HTTPException):
                    raise OSError(str(error)) from error
                raise

        # Raise outside the exception handler so the original error is unavailable to callers.
        raise OSError("Authenticated HTTP request failed")
