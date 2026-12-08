import importlib.util
import json
import os
import sys

from collector.lambda_function import collect_values
from feedback.lambda_function import publish_feedback


_STRATEGY_HANDLER = None


def _load_strategy_handler():
    global _STRATEGY_HANDLER
    if _STRATEGY_HANDLER is not None:
        return _STRATEGY_HANDLER

    strategy_dir = os.path.join(os.path.dirname(__file__), "strategy")
    strategy_file = os.path.join(strategy_dir, "lambda_function.py")
    if not os.path.isfile(strategy_file):
        raise RuntimeError(f"Strategy handler not found: {strategy_file}")

    if strategy_dir not in sys.path:
        sys.path.insert(0, strategy_dir)

    spec = importlib.util.spec_from_file_location("federated_strategy", strategy_file)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load strategy handler: {strategy_file}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    handler = getattr(module, "lambda_handler", None)
    if not callable(handler):
        raise RuntimeError("Strategy module must define a callable lambda_handler")

    _STRATEGY_HANDLER = handler
    return handler


def _federation():
    path = os.path.join(os.path.dirname(__file__), "federation.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


TWIN_ALIAS_SUFFIX = "_pipeline"


def _trigger(event, context):
    """Twin and strategy that fired.

    Every twin calls the pipeline through its own alias '<twin>_pipeline' (set up by the
    federation tool in the event registry), so the twin is the alias it was invoked with.
    """
    strategy = event.get("e", {}).get("action", {}).get("functionName")
    arn = getattr(context, "invoked_function_arn", "") or ""
    parts = arn.split(":")
    alias = parts[7] if len(parts) == 8 else None
    twin = alias[:-len(TWIN_ALIAS_SUFFIX)] if alias and alias.endswith(TWIN_ALIAS_SUFFIX) else None
    return {"twin": twin, "strategy": strategy}


def lambda_handler(event, context):
    collected_values = collect_values(event)
    federation = _federation()
    # reserved keys next to the new strategy name
    collected_values["twins"] = federation.get("twins", [])
    collected_values["topics"] = federation.get("topics", {})
    collected_values["trigger"] = _trigger(event, context)
    strategy_result = _load_strategy_handler()(collected_values, context)
    publish_feedback(strategy_result)
    return strategy_result
