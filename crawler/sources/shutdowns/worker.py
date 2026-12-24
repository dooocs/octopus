"""One site, one parser, one isolated subprocess. Mirrors deals/worker.py security boundaries."""

from __future__ import annotations

import importlib
import json
import re
import sys
import time
import traceback
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

try:
    import requests
except ImportError:  # pragma: no cover - stdlib fallback for minimal environments
    requests = None  # type: ignore[assignment]

from . import CATALOG, ShutdownError, module_name
from .page import ShutdownPage

CHALLENGE = re.compile(
    r"TencentCaptcha|TEOJsChallengeSdk|<title[^>]*>\s*(?:Just a moment|安全验证|访问验证|人机验证)"
    r"|访问请求可能对网站造成安全威胁|您访问的页面需要验证|请完成安全验证|访问被拦截",
    re.I,
)

USER_AGENT = "Octopus/1.0 (+https://github.com/dooocs/octopus)"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # pragma: no cover - urllib path
        return None


def validate_endpoint(url: str, host: str) -> None:
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname != host or u.port not in (443, None) or u.username or u.password:
        raise ShutdownError("unexpected_host", "validate_config", "核对入口域名和 HTTPS 配置", expected_host=host)


def _download_with_requests(site: Any, url: str, info: dict[str, Any]) -> bytes:
    host = urlsplit(url).hostname or ""
    limit = getattr(site, "MAX_BYTES", 4 * 1024 * 1024)
    with requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT})
        for _ in range(3):
            validate_endpoint(url, host)
            with session.get(
                url, timeout=(10, getattr(site, "READ_TIMEOUT", 18)), stream=True, allow_redirects=False
            ) as response:
                status = response.status_code
                info.update(
                    http_status=status,
                    content_type=response.headers.get("Content-Type", "").split(";")[0][:70],
                )
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                if status == 429:
                    retry = response.headers.get("Retry-After", "")
                    raise ShutdownError(
                        "rate_limited",
                        "fetch",
                        "本次停止，按站点限流要求调整频率",
                        retry_after_seconds=int(retry) if retry.isdigit() and len(retry) < 9 else None,
                    )
                if status in (401, 403, 451):
                    raise ShutdownError("access_denied", "fetch", "站点拒绝访问，核对公开入口或授权")
                if status != 200:
                    if response.headers.get("Retry-After"):
                        info["retry_deferred"] = True
                    raise ShutdownError("http_error", "fetch", "核对 HTTP 状态码与来源可用性")
                chunks = bytearray()
                for piece in response.iter_content(65536):
                    chunks.extend(piece)
                    if len(chunks) > limit:
                        raise ShutdownError(
                            "response_too_large", "fetch", "检查响应体大小与来源页类型", byte_limit=limit
                        )
                info["bytes"] = len(chunks)
                return bytes(chunks)
    raise ShutdownError("redirect_limit", "fetch", "核对入口重定向")


def _download_with_urllib(site: Any, url: str, info: dict[str, Any]) -> bytes:  # pragma: no cover - fallback
    host = urlsplit(url).hostname or ""
    limit = getattr(site, "MAX_BYTES", 4 * 1024 * 1024)
    timeout = getattr(site, "READ_TIMEOUT", 18)
    opener = build_opener(_NoRedirect)
    for _ in range(3):
        validate_endpoint(url, host)
        req = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = resp.status
                info.update(
                    http_status=status,
                    content_type=resp.headers.get("Content-Type", "").split(";")[0][:70],
                )
                chunks = bytearray()
                while True:
                    piece = resp.read(65536)
                    if not piece:
                        break
                    chunks.extend(piece)
                    if len(chunks) > limit:
                        raise ShutdownError(
                            "response_too_large", "fetch", "检查响应体大小与来源页类型", byte_limit=limit
                        )
                info["bytes"] = len(chunks)
                return bytes(chunks)
        except HTTPError as err:
            status = err.code
            info.update(
                http_status=status,
                content_type=err.headers.get("Content-Type", "").split(";")[0][:70] if err.headers else "",
            )
            if status in (301, 302, 303, 307, 308) and err.headers and err.headers.get("Location"):
                url = urljoin(url, err.headers["Location"])
                continue
            if status == 429:
                retry = (err.headers.get("Retry-After", "") if err.headers else "")
                raise ShutdownError(
                    "rate_limited",
                    "fetch",
                    "本次停止，按站点限流要求调整频率",
                    retry_after_seconds=int(retry) if retry.isdigit() and len(retry) < 9 else None,
                ) from None
            if status in (401, 403, 451):
                raise ShutdownError("access_denied", "fetch", "站点拒绝访问，核对公开入口或授权") from None
            if err.headers and err.headers.get("Retry-After"):
                info["retry_deferred"] = True
            raise ShutdownError("http_error", "fetch", "核对 HTTP 状态码与来源可用性") from None
        except URLError as err:
            raise ShutdownError("transport", "fetch", "核对站点网络、证书或响应流", exception=type(err).__name__) from None
    raise ShutdownError("redirect_limit", "fetch", "核对入口重定向")


def _download_once(site: Any, url: str, info: dict[str, Any]) -> bytes:
    if requests is not None:
        return _download_with_requests(site, url, info)
    return _download_with_urllib(site, url, info)


def download(site: Any, url: str, info: dict[str, Any]) -> bytes:
    attempts = getattr(site, "ATTEMPTS", 1)
    timeout_exc: tuple[type[BaseException], ...] = (TimeoutError,)
    if requests is not None:
        timeout_exc = (TimeoutError, requests.Timeout)
    for attempt in range(1, attempts + 1):
        info["attempts"] = attempt
        try:
            return _download_once(site, url, info)
        except timeout_exc:
            if attempt >= attempts:
                raise
        except ShutdownError as exc:
            if (
                attempt >= attempts
                or exc.detail["code"] != "http_error"
                or info.get("http_status") not in (502, 503, 504)
                or info.get("retry_deferred")
            ):
                raise
        time.sleep(1)
    raise ShutdownError("no_attempt", "fetch", "检查站点请求策略")


def parse_bytes(
    site: Any,
    url: str,
    raw: bytes,
    snapshot: str,
    limit: int,
    info: dict[str, Any],
) -> list[dict[str, Any]]:
    if not raw.strip():
        raise ShutdownError("empty_response", "fetch", "响应体为空")
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            body = raw.decode("gb18030")
        except UnicodeDecodeError:
            raise ShutdownError("encoding", "decode", "检查响应编码") from None
    if CHALLENGE.search(body[:50000]):
        raise ShutdownError("challenge", "fetch", "返回验证页，停止访问，等待公开或授权渠道")
    page = ShutdownPage(url, body, snapshot, limit=limit)
    try:
        site.parse(page)
        rows, stats = page.finish()
    except ShutdownError:
        info.update(counts=dict(page.stats))
        raise
    info.update(counts=stats, result="candidates" if rows else "no_shutdowns")
    return rows


def execute(job: dict[str, Any]) -> dict[str, Any]:
    start = time.monotonic()
    slug = job["site"]
    info: dict[str, Any] = {"parser": slug, "catalog_id": CATALOG[slug]}
    stage = "load_parser"
    req_timeout = (TimeoutError, requests.Timeout) if requests is not None else (TimeoutError,)
    req_exc = (requests.RequestException,) if requests is not None else ()
    try:
        site = importlib.import_module(f"{__package__}.sites.{module_name(slug)}")
        stage = "validate_config"
        validate_endpoint(job["url"], site.HOST)
        endpoints = getattr(site, "ENDPOINTS", None)
        if endpoints:
            urls = tuple(endpoints)[:4]
            for ep in urls:
                validate_endpoint(ep, site.HOST)
        else:
            single = getattr(site, "ENDPOINT", job["url"])
            validate_endpoint(single, site.HOST)
            urls = (single,)
        info["host"] = urlsplit(urls[0]).hostname
        merged: dict[str, dict[str, Any]] = {}
        total_counts: dict[str, int] = {}
        for ep in urls:
            stage = "fetch"
            raw = download(site, ep, info)
            stage = "parse"
            rows = parse_bytes(site, job["url"], raw, job["snapshot"], job["limit"], info)
            for k, v in (info.get("counts") or {}).items():
                total_counts[k] = total_counts.get(k, 0) + int(v)
            for row in rows:
                if len(merged) < job["limit"]:
                    merged.setdefault(row["url"], row)
        final_rows = list(merged.values())
        info["counts"] = total_counts
        info["result"] = "candidates" if final_rows else "no_shutdowns"
        return {"rows": final_rows, "info": info}
    except ShutdownError as exc:
        info.update(exc.detail)
    except req_timeout:
        info.update(code="timeout", stage=stage, hint="检查连接或读取超时")
    except req_exc as exc:
        info.update(
            code="transport", stage=stage, hint="核对站点网络、证书或响应流", exception=type(exc).__name__
        )
    except Exception as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        info.update(
            code="parser_error" if stage == "parse" else "worker_error",
            stage=stage,
            hint="核对站点模块及输入结构",
            exception=type(exc).__name__,
            frames=[f"{f.filename.split('/')[-1]}:{f.lineno}:{f.name}" for f in frames[-4:]],
        )
    finally:
        info["elapsed_ms"] = int((time.monotonic() - start) * 1000)
    return {"error": info}


def main() -> None:
    if sys.platform.startswith("linux"):
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = 512 * 1024 * 1024
        if soft == resource.RLIM_INFINITY or soft > cap:
            resource.setrlimit(resource.RLIMIT_AS, (cap, hard))
    print(json.dumps(execute(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
