"""
Retry Middleware for LangGraph node functions.

What it does
------------
Wraps a LangGraph node callable with exponential-backoff retry logic for
transient errors (network, AWS SDK throttling, LLM output-parser failures).

This is the **node-level** retry layer and is independent of the graph-level
Planner → Reviewer feedback loop managed in planning_subgraph.py.

Retry policy
------------
- Uses `tenacity` for retry orchestration.
- Default: up to 3 attempts, exponential backoff (1 s → 2 s → 4 s, cap 10 s).
- Retried exceptions:
    * botocore.exceptions.ClientError  (AWS SDK transient errors)
    * langchain_core.exceptions.OutputParserException
    * Any other Exception (unless explicitly excluded via `reraise_on`)
- Non-retried: exceptions listed in `reraise_on` are re-raised immediately.

Usage
-----
    from digital_worker.agents.planner.middleware.retry_middleware import (
        RetryMiddleware,
    )

    @RetryMiddleware(max_attempts=3, wait_seconds=1.0)
    async def planner_node(state: PlannerGraphState) -> dict:
        ...

Stacking with ToDoMiddleware
----------------------------
Apply RetryMiddleware **first** (outermost) so the ToDo pre/post hooks fire
exactly once, wrapping the retried work:

    @ToDoMiddleware("planner_node")   # innermost — fires once
    @RetryMiddleware(max_attempts=3)  # outermost — retries the whole thing
    async def planner_node(state): ...

Wait — the standard Python decorator stacking order means the bottom-most
decorator is applied first.  In the usage above, @RetryMiddleware wraps the
original fn first, then @ToDoMiddleware wraps the retry-wrapped fn.  This
means:
  - ToDo pre-hook fires once
  - Retry attempts the original fn up to max_attempts times
  - ToDo post-hook fires once (COMPLETED or FAILED after all retries exhausted)
"""

from __future__ import annotations

import asyncio
import functools
import logging
from typing import Any, Callable, Sequence, Type

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default retried exception types
# ---------------------------------------------------------------------------
# We import lazily to avoid hard dependency failures in environments where
# botocore or langchain_core may not yet be installed when this module is
# first imported.  The actual retry check happens at runtime.

_DEFAULT_RETRY_EXCEPTIONS: tuple[Type[Exception], ...] = (Exception,)


def _get_retry_exceptions(
    extra: Sequence[Type[Exception]] | None,
) -> tuple[Type[Exception], ...]:
    """Build the tuple of exception types to retry on."""
    base: list[Type[Exception]] = []

    try:
        import botocore.exceptions  # noqa: PLC0415

        base.append(botocore.exceptions.ClientError)
    except ImportError:
        pass

    try:
        from langchain_core.exceptions import OutputParserException  # noqa: PLC0415

        base.append(OutputParserException)
    except ImportError:
        pass

    if extra:
        base.extend(extra)

    # Fallback: catch any Exception so the middleware is useful even when
    # optional dependencies are absent.
    if not base:
        base.append(Exception)

    return tuple(base)


# ---------------------------------------------------------------------------
# RetryMiddleware class
# ---------------------------------------------------------------------------


class RetryMiddleware:
    """
    Callable class that acts as a decorator factory for LangGraph node functions.

    Parameters
    ----------
    max_attempts : int
        Total number of attempts (including the first call).  Default: 3.
    wait_seconds : float
        Base wait time in seconds for exponential backoff.  Default: 1.0.
        Actual wait = wait_seconds * 2^(attempt - 1), capped at 10 s.
    extra_retry_on : sequence of Exception subclasses, optional
        Additional exception types to retry on (appended to the default set).
    reraise_on : sequence of Exception subclasses, optional
        Exception types that should be re-raised immediately without retry
        (e.g. ValueError for programmer errors).
    """

    def __init__(
        self,
        max_attempts: int = 3,
        wait_seconds: float = 1.0,
        extra_retry_on: Sequence[Type[Exception]] | None = None,
        reraise_on: Sequence[Type[Exception]] | None = None,
    ) -> None:
        self.max_attempts = max_attempts
        self.wait_seconds = wait_seconds
        self._retry_exceptions = _get_retry_exceptions(extra_retry_on)
        self._reraise_on: tuple[Type[Exception], ...] = (
            tuple(reraise_on) if reraise_on else ()
        )

    # ------------------------------------------------------------------
    # Internal: build a tenacity retry decorator
    # ------------------------------------------------------------------

    def _build_tenacity_retry(self) -> Any:
        return retry(
            stop=stop_after_attempt(self.max_attempts),
            wait=wait_exponential(
                multiplier=self.wait_seconds,
                min=self.wait_seconds,
                max=10,
            ),
            retry=retry_if_exception_type(self._retry_exceptions),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )

    # ------------------------------------------------------------------
    # Decorator entry point
    # ------------------------------------------------------------------

    def __call__(self, fn: Callable) -> Callable:
        """Decorate a sync or async LangGraph node function."""
        tenacity_retry = self._build_tenacity_retry()
        reraise_on = self._reraise_on

        if asyncio.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def async_wrapper(state: dict, *args: Any, **kwargs: Any) -> dict:
                # Re-raise immediately for excluded exception types
                async def _call() -> dict:
                    try:
                        return await fn(state, *args, **kwargs)
                    except Exception as exc:
                        if reraise_on and isinstance(exc, reraise_on):
                            raise
                        raise

                retried = tenacity_retry(_call)

                try:
                    return await retried()
                except Exception as exc:
                    logger.error(
                        "[RetryMiddleware] %s | all %d attempts exhausted | error=%s",
                        fn.__name__,
                        self.max_attempts,
                        exc,
                    )
                    raise

            return async_wrapper

        else:
            @functools.wraps(fn)
            def sync_wrapper(state: dict, *args: Any, **kwargs: Any) -> dict:
                def _call() -> dict:
                    try:
                        return fn(state, *args, **kwargs)
                    except Exception as exc:
                        if reraise_on and isinstance(exc, reraise_on):
                            raise
                        raise

                retried = tenacity_retry(_call)

                try:
                    return retried()
                except Exception as exc:
                    logger.error(
                        "[RetryMiddleware] %s | all %d attempts exhausted | error=%s",
                        fn.__name__,
                        self.max_attempts,
                        exc,
                    )
                    raise

            return sync_wrapper
