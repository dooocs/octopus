"""One site, one parser, one response. Run in a fresh interpreter per site."""

from __future__ import annotations

import importlib
import json
import re
import sys
import time
import traceback
from urllib.parse import urljoin, urlsplit

import requests

from . import CATALOG, DealError, module_name
from .page import Page

CHALLENGE = re.compile(
    r"TencentCaptcha|TEOJsChallengeSdk|<title[^>]*>\s*(?:Just a moment|安全验证|访问验证|人机验证)"
    r"|访问请求可能对网站造成安全威胁|您访问的页面需要验证|请完成安全验证|访问被拦截",
    re.I,
)


def validate_endpoint(url, host):
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname != host or u.port not in (443, None) or u.username or u.password:
        raise DealError("unexpected_host", "validate_config", "核对入口域名和 HTTPS 配置", expected_host=host)


def _download_once(site, url, info):
    host = urlsplit(url).hostname
    limit = getattr(site, "MAX_BYTES", 4 * 1024 * 1024)
    with requests.Session() as session:
        session.headers.update({"User-Agent": "Octopus/1.0 (+https://github.com/dooocs/octopus)"})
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
                    raise DealError(
                        "rate_limited",
                        "fetch",
                        "本次停止，按站点限流要求调整频率",
                        retry_after_seconds=int(retry) if retry.isdigit() and len(retry) < 9 else None,
                    )
                if status in (401, 403, 451):
                    raise DealError("access_denied", "fetch", "站点拒绝访问，核对公开入口或授权")
                if status != 200:
                    if response.headers.get("Retry-After"):
                        info["retry_deferred"] = True
                    raise DealError("http_error", "fetch", "核对 HTTP 状态码与来源可用性")
                chunks = bytearray()
                for piece in response.iter_content(65536):
                    chunks.extend(piece)
                    if len(chunks) > limit:
                        raise DealError(
                            "response_too_large", "fetch", "检查响应体大小与来源页类型", byte_limit=limit
                        )
                info["bytes"] = len(chunks)
                return bytes(chunks)
    raise DealError("redirect_limit", "fetch", "核对入口重定向")


def download(site, url, info):
    # Optional single recovery for transient gateway failures. No retries for
    # denied, rate-limited or challenge responses, no switching user agents.
    attempts = getattr(site, "ATTEMPTS", 1)
    for attempt in range(1, attempts + 1):
        info["attempts"] = attempt
        try:
            return _download_once(site, url, info)
        except requests.Timeout:
            if attempt >= attempts:
                raise
        except DealError as exc:
            if (
                attempt >= attempts
                or exc.detail["code"] != "http_error"
                or info.get("http_status") not in (502, 503, 504)
                or info.get("retry_deferred")
            ):
                raise
        time.sleep(1)
    raise DealError("no_attempt", "fetch", "检查站点请求策略")


def parse_bytes(site, url, raw, snapshot, limit, info):
    if not raw.strip():
        raise DealError("empty_response", "fetch", "响应体为空")
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            body = raw.decode("gb18030")
        except UnicodeDecodeError:
            raise DealError("encoding", "decode", "检查响应编码") from None
    if CHALLENGE.search(body[:50000]):
        raise DealError("challenge", "fetch", "返回验证页，停止访问，等待公开或授权渠道")
    if re.search(r"正在加载.{0,240}重新加载", body[:50000], re.S) and not re.search(
        r'href=["\'][^"\']*/t/', body
    ):
        raise DealError("dynamic_page", "parse", "仅返回前端加载页面，检查是否有公开数据源")
    page = Page(url, body, snapshot, limit=limit)
    try:
        site.parse(page)
        rows, stats = page.finish()
    except DealError:
        info.update(counts=dict(page.stats))
        raise
    info.update(counts=stats, result="candidates" if rows else "no_offers")
    return rows


def execute(job):
    start = time.monotonic()
    slug = job["site"]
    info = {"parser": slug, "catalog_id": CATALOG[slug]}
    stage = "load_parser"
    try:
        site = importlib.import_module(f"{__package__}.sites.{module_name(slug)}")
        stage = "validate_config"
        validate_endpoint(job["url"], site.HOST)
        url = getattr(site, "ENDPOINT", job["url"])
        info["host"] = urlsplit(url).hostname
        stage = "fetch"
        raw = download(site, url, info)
        stage = "parse"
        rows = parse_bytes(site, job["url"], raw, job["snapshot"], job["limit"], info)
        return {"rows": rows, "info": info}
    except DealError as exc:
        info.update(exc.detail)
    except requests.Timeout:
        info.update(code="timeout", stage=stage, hint="检查连接或读取超时")
    except requests.RequestException as exc:
        info.update(
            code="transport", stage=stage, hint="核对站点网络、证书或响应流", exception=type(exc).__name__
        )
    except Exception as exc:
        # Avoid logging arbitrary page content, request URLs or error representations.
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


def main():
    if sys.platform.startswith("linux"):
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = 512 * 1024 * 1024
        if soft == resource.RLIM_INFINITY or soft > cap:
            resource.setrlimit(resource.RLIMIT_AS, (cap, hard))
    print(json.dumps(execute(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
