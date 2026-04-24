"""
ToDo Middleware for LangGraph node functions.

What it does
------------
Wraps a LangGraph node callable so that every invocation is automatically
tracked as a structured ToDo task inside the graph state.

Lifecycle per node call:
  1. Pre-hook  : append a ToDoItem with status=IN_PROGRESS to state["todo_list"]
  2. Execute   : call the original node function
  3. Post-hook : find that item and mark it COMPLETED
                 (or FAILED if an exception is raised, then re-raise)

Usage
-----
    from digital_worker.agents.planner.middleware.todo_middleware import (
        ToDoMiddleware,
    )

    @ToDoMiddleware("planner_node")
    async def planner_node(state: PlannerGraphState) -> dict:
        ...

The decorator is compatible with both sync and async node functions.
LangGraph merges the returned dict patch from the node with the current state,
so the middleware appends to the existing todo_list rather than replacing it.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import uuid
from typing import Any, Callable

from digital_worker.agents.planner.schema import ToDoItem, ToDoStatus

logger = logging.getLogger(__name__)


class ToDoMiddleware:
    """
    Callable class that acts as a decorator factory for LangGraph node functions.

    Parameters
    ----------
    node_name : str
        Logical name of the node being wrapped (used in the ToDoItem label).
    task_name : str, optional
        Human-readable task name stored in the ToDoItem.
        Defaults to "<node_name> execution".
    """

    def __init__(self, node_name: str, task_name: str | None = None) -> None:
        self.node_name = node_name
        self.task_name = task_name or f"{node_name} execution"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _make_todo_item(self, item_id: str) -> ToDoItem:
        return ToDoItem(
            id=item_id,
            task_name=self.task_name,
            node_name=self.node_name,
            status=ToDoStatus.IN_PROGRESS,
        )

    @staticmethod
    def _inject_todo(state: dict, item: ToDoItem) -> dict:
        """
        Return a state patch that appends the new item to todo_list.
        We do NOT mutate the original state dict; we build a patch that
        LangGraph will merge via the reducer.
        """
        existing: list[ToDoItem] = list(state.get("todo_list", []) or [])
        return {"todo_list": existing + [item]}

    @staticmethod
    def _update_todo(state: dict, item_id: str, updated: ToDoItem) -> dict:
        """
        Return a state patch with the matching item replaced.
        """
        existing: list[ToDoItem] = list(state.get("todo_list", []) or [])
        updated_list = [
            updated if t.id == item_id else t for t in existing
        ]
        return {"todo_list": updated_list}

    # ------------------------------------------------------------------
    # Decorator entry point
    # ------------------------------------------------------------------

    def __call__(self, fn: Callable) -> Callable:
        """Decorate a sync or async LangGraph node function."""

        if asyncio.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def async_wrapper(state: dict, *args: Any, **kwargs: Any) -> dict:
                item_id = f"todo_{self.node_name}_{uuid.uuid4().hex[:8]}"
                todo_item = self._make_todo_item(item_id)

                # Pre-hook: inject IN_PROGRESS item into state patch
                pre_patch = self._inject_todo(state, todo_item)
                # Merge pre_patch into a local copy so the node sees the item
                augmented_state = {**state, **pre_patch}

                logger.info(
                    "[ToDoMiddleware] %s | task='%s' | status=IN_PROGRESS | id=%s",
                    self.node_name,
                    self.task_name,
                    item_id,
                )

                try:
                    result: dict = await fn(augmented_state, *args, **kwargs)
                except Exception as exc:
                    # Post-hook (failure): mark FAILED, merge patch, re-raise
                    failed_item = todo_item.mark_failed(str(exc))
                    fail_patch = self._update_todo(augmented_state, item_id, failed_item)
                    logger.error(
                        "[ToDoMiddleware] %s | task='%s' | status=FAILED | error=%s",
                        self.node_name,
                        self.task_name,
                        exc,
                    )
                    # Surface the failure in the returned state so the graph
                    # can inspect it, then re-raise so LangGraph handles the error
                    raise exc

                # Post-hook (success): mark COMPLETED
                completed_item = todo_item.mark_completed()
                complete_patch = self._update_todo(augmented_state, item_id, completed_item)

                logger.info(
                    "[ToDoMiddleware] %s | task='%s' | status=COMPLETED | id=%s",
                    self.node_name,
                    self.task_name,
                    item_id,
                )

                # Merge todo update into the node's result patch
                merged = {**result}
                merged["todo_list"] = complete_patch["todo_list"]
                return merged

            return async_wrapper

        else:
            @functools.wraps(fn)
            def sync_wrapper(state: dict, *args: Any, **kwargs: Any) -> dict:
                item_id = f"todo_{self.node_name}_{uuid.uuid4().hex[:8]}"
                todo_item = self._make_todo_item(item_id)

                pre_patch = self._inject_todo(state, todo_item)
                augmented_state = {**state, **pre_patch}

                logger.info(
                    "[ToDoMiddleware] %s | task='%s' | status=IN_PROGRESS | id=%s",
                    self.node_name,
                    self.task_name,
                    item_id,
                )

                try:
                    result: dict = fn(augmented_state, *args, **kwargs)
                except Exception as exc:
                    failed_item = todo_item.mark_failed(str(exc))
                    logger.error(
                        "[ToDoMiddleware] %s | task='%s' | status=FAILED | error=%s",
                        self.node_name,
                        self.task_name,
                        exc,
                    )
                    raise type(exc)(str(exc)) from exc

                completed_item = todo_item.mark_completed()
                complete_patch = self._update_todo(augmented_state, item_id, completed_item)

                logger.info(
                    "[ToDoMiddleware] %s | task='%s' | status=COMPLETED | id=%s",
                    self.node_name,
                    self.task_name,
                    item_id,
                )

                merged = {**result}
                merged["todo_list"] = complete_patch["todo_list"]
                return merged

            return sync_wrapper
