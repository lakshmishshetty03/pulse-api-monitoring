import asyncio
import json
from datetime import timedelta
from time import monotonic

import httpx

from .monitoring import ProbeResult

MAX_BODY = 64 * 1024


async def canary(client, settings):
    try:
        async with asyncio.timeout(2):
            async with client.stream("GET", settings.target("healthy")) as response:
                return response.status_code == 200
    except (TimeoutError, httpx.HTTPError):
        return False


def passes_assertion(data, assertion):
    if assertion["kind"] == "contains":
        return assertion["value"] in data.decode("utf-8", errors="replace")
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        return False
    key = assertion["key"]
    if not isinstance(value, dict) or key not in value:
        return False
    received, expected = value[key], assertion["value"]
    if type(received) is type(expected):
        return received == expected
    return (
        type(received) in (float, int) and type(expected) in (float, int) and received == expected
    )


async def probe(client, settings, job, canary_ok):
    timer = monotonic()
    # Use the same UTC reference as the schedule, even if the worker host's clock differs.
    started = job["claimed_at"] + timedelta(seconds=timer - job["claim_clock"])
    status = latency = None

    def measured(outcome, reason):
        return ProbeResult(
            outcome, reason, started, round((monotonic() - timer) * 1000), status, latency
        )

    try:
        url = settings.target(job["target_key"])
    except KeyError:
        return measured("unknown", "target_not_allowed")
    timeout = job["timeout_ms"] / 1000
    limits = httpx.Timeout(timeout, pool=min(0.5, timeout))
    try:
        async with asyncio.timeout(timeout):
            async with client.stream(
                job["method"],
                url,
                headers={**job["headers"], "accept-encoding": "identity"},
                timeout=limits,
            ) as response:
                status = response.status_code
                latency = round((monotonic() - timer) * 1000)
                if status not in job["expected_codes"]:
                    return measured("fail", "unexpected_status")
                if job["assertion"]:
                    # Fixed fixtures serve identity bytes. Avoid decoder allocation for compressed bodies.
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        return measured("fail", "unsupported_content_encoding")
                    data = bytearray()
                    async for chunk in response.aiter_raw(chunk_size=8192):
                        if len(data) + len(chunk) > MAX_BODY:
                            return measured("fail", "body_limit")
                        data.extend(chunk)
                    if not passes_assertion(data, job["assertion"]):
                        return measured("fail", "assertion_mismatch")
                elif (
                    job["method"] == "GET" and response.headers.get("content-length", "").isdigit()
                ):
                    size = int(response.headers["content-length"])
                    if (
                        size <= 4096
                        and response.headers.get("content-encoding", "identity") == "identity"
                    ):
                        async for _ in response.aiter_raw():
                            pass
                if job["slow_ms"] is not None and latency > job["slow_ms"]:
                    return measured("slow", "latency_threshold")
                return measured("pass", "expected_response")
    except httpx.PoolTimeout:
        return measured("unknown", "pool_exhausted")
    except (TimeoutError, httpx.TimeoutException):
        return measured(
            "fail" if canary_ok else "unknown", "timeout" if canary_ok else "probe_unhealthy"
        )
    except httpx.TransportError:
        return measured(
            "fail" if canary_ok else "unknown", "transport" if canary_ok else "probe_unhealthy"
        )
