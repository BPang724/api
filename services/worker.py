import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from typing import Any


class WorkerError(Exception):
    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _worker_url(path: str) -> str:
    base_url = os.getenv("WORKER_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise WorkerError("WORKER_BASE_URL is not configured.", status_code=503)
    try:
        parsed_url = urlsplit(base_url)
    except ValueError as exc:
        raise WorkerError("WORKER_BASE_URL is misconfigured.", status_code=503) from exc
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        raise WorkerError(
            "WORKER_BASE_URL must use HTTP or HTTPS.",
            status_code=503,
        )
    return f"{base_url}{path}"


def _timeout_seconds() -> float:
    raw_timeout = os.getenv("WORKER_HTTP_TIMEOUT_SECONDS", "15")
    try:
        timeout = float(raw_timeout)
    except ValueError as exc:
        raise WorkerError(
            "WORKER_HTTP_TIMEOUT_SECONDS is misconfigured.",
            status_code=503,
        ) from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise WorkerError(
            "WORKER_HTTP_TIMEOUT_SECONDS must be greater than zero.",
            status_code=503,
        )
    return timeout


def _request(path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = (
        json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = Request(
        _worker_url(path),
        data=data,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="POST" if data is not None else "GET",
    )
    try:
        with urlopen(request, timeout=_timeout_seconds()) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(body).get("detail", body)
        except (json.JSONDecodeError, AttributeError):
            detail = body
        raise WorkerError(
            f"Worker returned HTTP {exc.code}: {detail}",
            status_code=502,
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise WorkerError("Worker is unreachable or timed out.") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkerError("Worker returned invalid JSON.") from exc

    if not isinstance(result, dict):
        raise WorkerError("Worker response must be a JSON object.")
    return result


def start_worker_run(payload: dict[str, Any]) -> dict[str, Any]:
    return _request("/run", payload=payload)


def get_worker_run_status(worker_run_id: str) -> dict[str, Any]:
    return _request(f"/status/{quote(worker_run_id, safe='')}")

