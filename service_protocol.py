"""Cross-plugin service contract exposed by Parsing Assistant."""

from __future__ import annotations

from typing import Any, Protocol

try:  # pragma: no cover - depends on the AstrBot runtime version
    from astrbot.api.star import service_contract
except Exception:  # pragma: no cover

    def service_contract(name: str):  # type: ignore[misc]
        def decorator(cls: Any) -> Any:
            return cls

        return decorator


@service_contract("parsing-assistant")
class ParsingAssistantService(Protocol):
    """Service contract other AstrBot plugins can resolve via ``context.service``."""

    async def parse(self, url: str, download_media: bool = False) -> dict[str, Any]:
        """Parse a link and return the normalized media dictionary."""
        ...

    async def health(self) -> dict[str, Any]:
        """Check backend connectivity and return service status."""
        ...