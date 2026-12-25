"""Async HTTP client for the optional REST parsing service."""

from __future__ import annotations

import time
from typing import Any

import httpx

from astrbot.api import logger

from .config import normalize_base_url
from .models import ParsedMedia, normalize_media

USER_AGENT = "AstrBot-ParsingAssistant/0.1.1"


class ParserAPIError(Exception):
    """Raised when the parsing service cannot parse a link or is unreachable."""

    def __init__(
        self,
        message: str,
        *,
        retcode: int | None = None,
        error_code: str | None = None,
        retdesc: str | None = None,
        client_error: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retcode = retcode
        self.error_code = error_code
        self.retdesc = retdesc or message
        self.client_error = client_error


class ParserAPIClient:
    """Thin client around ``POST /api/v1/parse`` and ``GET /api/health``."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str = "",
        timeout: int = 30,
        proxy: str = "",
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.api_key = (api_key or "").strip()
        self.timeout = max(3, int(timeout))
        self.proxy = (proxy or "").strip()
        self._client: httpx.AsyncClient | None = None

    # region client lifecycle -------------------------------------------
    def _new_client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "headers": headers,
        }
        if self.proxy:
            try:
                return httpx.AsyncClient(proxy=self.proxy, **kwargs)
            except TypeError:  # older httpx versions
                return httpx.AsyncClient(proxies=self.proxy, **kwargs)
        return httpx.AsyncClient(**kwargs)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = self._new_client(
                httpx.Timeout(
                    timeout=self.timeout,
                    connect=min(10.0, float(self.timeout)),
                )
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
            except Exception:
                logger.debug("关闭解析服务 HTTP 客户端时出错", exc_info=True)
        self._client = None

    async def reconfigure(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: int | None = None,
        proxy: str | None = None,
    ) -> bool:
        """Apply new connection settings, closing the pooled client if needed."""
        changed = False
        if base_url is not None:
            normalized = normalize_base_url(base_url)
            if normalized != self.base_url:
                self.base_url = normalized
                changed = True
        if api_key is not None:
            cleaned = str(api_key).strip()
            if cleaned != self.api_key:
                self.api_key = cleaned
                changed = True
        if timeout is not None:
            new_timeout = max(3, int(timeout))
            if new_timeout != self.timeout:
                self.timeout = new_timeout
                changed = True
        if proxy is not None:
            cleaned = str(proxy).strip()
            if cleaned != self.proxy:
                self.proxy = cleaned
                changed = True
        if changed:
            await self.close()
        return changed

    # endregion

    # region API calls --------------------------------------------------
    async def parse(self, text: str) -> ParsedMedia:
        """Parse a share link / share text and return normalized media data."""
        content = (text or "").strip()
        if not content:
            raise ParserAPIError(
                "请提供包含分享链接的文本",
                retcode=400,
                error_code="INVALID_TEXT",
                retdesc="请提供包含分享链接的文本",
            )

        endpoint = f"{self.base_url}/api/v1/parse"
        try:
            response = await self._get_client().post(endpoint, json={"text": content})
        except httpx.TimeoutException as exc:
            raise ParserAPIError(
                "解析服务请求超时",
                retcode=504,
                error_code="CLIENT_TIMEOUT",
                client_error="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise ParserAPIError(
                f"无法连接解析服务：{exc}",
                error_code="CLIENT_CONNECT",
                client_error="connect",
            ) from exc

        payload = self._decode_json(response)
        if payload is None:
            raise ParserAPIError(
                f"解析服务返回了无法识别的内容（HTTP {response.status_code}）",
                retcode=response.status_code,
                error_code="INVALID_RESPONSE",
                client_error="invalid_response",
            )

        raw_retcode = payload.get("retcode")
        try:
            retcode = int(raw_retcode) if raw_retcode is not None else response.status_code
        except (TypeError, ValueError):
            retcode = response.status_code
        retdesc = str(payload.get("retdesc") or "").strip()
        error_code = payload.get("error_code")
        error_code = str(error_code).strip() if error_code else None
        data = payload.get("data")
        succ = payload.get("succ")

        succeeded = succ is True or (
            succ is None and 200 <= retcode < 300 and isinstance(data, dict)
        )
        if not succeeded or not isinstance(data, dict):
            raise ParserAPIError(
                retdesc or f"解析失败（HTTP {response.status_code}）",
                retcode=retcode,
                error_code=error_code,
                retdesc=retdesc or f"解析失败（HTTP {response.status_code}）",
            )

        return normalize_media(data)

    async def health(self) -> tuple[bool, str]:
        """Check whether the parsing service is reachable."""
        endpoint = f"{self.base_url}/api/health"
        started = time.perf_counter()
        try:
            client = self._get_client()
            response = await client.get(endpoint, timeout=httpx.Timeout(5.0))
        except httpx.TimeoutException:
            return False, "连接超时"
        except httpx.HTTPError as exc:
            return False, f"无法连接（{exc}）"
        elapsed_ms = (time.perf_counter() - started) * 1000
        if 200 <= response.status_code < 300:
            return True, f"在线（HTTP {response.status_code}，{elapsed_ms:.0f} ms）"
        return False, f"服务返回 HTTP {response.status_code}"

    @staticmethod
    def _decode_json(response: httpx.Response) -> dict[str, Any] | None:
        try:
            payload = response.json()
        except Exception:
            return None
        if isinstance(payload, dict):
            return payload
        return None

    # endregion