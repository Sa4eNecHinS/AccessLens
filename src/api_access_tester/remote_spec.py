"""Import one explicitly configured OpenAPI document, never API operations."""

from urllib.parse import urlsplit

import httpx

from .io import MAX_BYTES, InputError, decode_mapping
from .openapi import parse_spec


def fetch_document(config: dict) -> bytes:
    target = config.get("target")
    if (set(config) != {"target"} or not isinstance(target, dict)
            or set(target) != {"openapi_url"}):
        raise InputError("specification source must contain only target.openapi_url")
    raw = target["openapi_url"]
    error = (
        "target.openapi_url needs an absolute HTTP(S) URL with no credentials, query or fragment"
    )
    if (not isinstance(raw, str) or any(c.isspace() or not c.isprintable() for c in raw)
            or any(c in raw for c in "?#\\")):
        raise InputError(error)
    try:
        parts = urlsplit(raw)
        port = parts.port
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username is not None or port == 0):
            raise ValueError
        url = httpx.URL(raw)
    except (ValueError, httpx.InvalidURL):
        raise InputError(error) from None
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False, trust_env=False) as client:
            with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code != 200:
                    raise InputError(f"OpenAPI download: received HTTP {response.status_code}")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise InputError("OpenAPI download: compressed responses are unsupported")
                payload = bytearray()
                for chunk in response.iter_raw(chunk_size=65536):
                    if len(chunk) > MAX_BYTES - len(payload):
                        raise InputError("OpenAPI download: exceeds the 2 MiB limit")
                    payload.extend(chunk)
    except httpx.TimeoutException:
        raise InputError("OpenAPI download: timed out") from None
    except (httpx.RequestError, httpx.InvalidURL):
        raise InputError("OpenAPI download: could not retrieve specification") from None
    data = bytes(payload)
    parse_spec(decode_mapping(data, "OpenAPI"))
    return data
