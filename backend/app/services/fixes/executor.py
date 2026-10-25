"""Safe executor for registered, confirmed fixes."""

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from app.services.fixes.models import FixResult
from app.services.fixes.platform import is_windows
from app.services.fixes.registry import FixNotFoundError, FixRegistry


_logger = logging.getLogger("techfix.fixes")


class FixExecutor:
    """Execute only actions looked up by ID in a trusted ``FixRegistry``."""

    def __init__(self, registry: FixRegistry, platform_detector: Callable[[], bool] = is_windows) -> None:
        self._registry = registry
        self._platform_detector = platform_detector

    def execute(self, fix_id: str, confirmed: bool = False) -> FixResult:
        """Run a registered fix after platform and confirmation checks."""
        timestamp = datetime.now(timezone.utc)
        try:
            registered = self._registry.get_fix(fix_id)
        except FixNotFoundError:
            return FixResult(
                fix_id=fix_id,
                status="unavailable",
                message="The requested fix is not available.",
                timestamp=timestamp,
            )

        fix = registered.metadata
        if fix.supported_platform.lower() == "windows" and not self._platform_detector():
            return FixResult(
                fix_id=fix_id,
                status="not_supported",
                message="This fix is supported only on Windows.",
                timestamp=timestamp,
            )
        if fix.requires_confirmation and not confirmed:
            return FixResult(
                fix_id=fix_id,
                status="denied",
                message="Explicit user confirmation is required for this fix.",
                timestamp=timestamp,
            )

        try:
            outcome = registered.action()
            verification_result: bool | None = None
            if registered.verification is not None:
                verification_result = registered.verification()
                if not verification_result:
                    return FixResult(
                        fix_id=fix_id,
                        status="failed",
                        message="The fix ran, but verification did not succeed.",
                        details=outcome.details,
                        verification_result=False,
                        timestamp=timestamp,
                    )
            return FixResult(
                fix_id=fix_id,
                status="success",
                message=outcome.message,
                details=outcome.details,
                verification_result=verification_result,
                timestamp=timestamp,
            )
        except Exception as error:
            _logger.exception("Fix execution or verification failed for fix_id=%s", fix_id)
            return FixResult(
                fix_id=fix_id,
                status="failed",
                message="The predefined fix could not be completed.",
                details={"error_type": type(error).__name__},
                timestamp=timestamp,
            )
