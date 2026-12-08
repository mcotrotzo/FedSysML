import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import support  # noqa: F401
from feedback import lambda_function as feedback
from pipeline import lambda_function as pipeline
from domain.terraform import _federation_description

FEDERATION = {
    "name": "ExperimentFederation",
    "strategies": ["TwinA.experimentStrategy", "TwinB.experimentStrategy"],
    "twins": ["TwinA", "TwinB"],
    "topic": None,
    "topics": {"TwinA": "TwinA/iot-data", "TwinB": "TwinB/iot-data"},
}


class FederationDescriptionTests(unittest.TestCase):
    def test_twins_come_from_strategies_in_order_without_duplicates(self):
        ns = SimpleNamespace(
            name="ExperimentFederation",
            strategies=["TwinB.s", "TwinA.s", "TwinB.t"],
            feedback=SimpleNamespace(topic=None, topics={"TwinA": "TwinA/iot-data"}),
        )
        description = _federation_description(ns)
        self.assertEqual(["TwinB", "TwinA"], description["twins"])
        self.assertEqual({"TwinA": "TwinA/iot-data"}, description["topics"])


def load_twin_configs():
    import importlib.util
    path = os.path.join(os.path.dirname(__file__), "..", "src", "lambda_functions", "twin_config.py")
    spec = importlib.util.spec_from_file_location("twin_configs_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PipelineContextTests(unittest.TestCase):
    def run_pipeline(self, strategy, context, collected=None):
        configs = load_twin_configs()
        collected = collected if collected is not None else {"ExperimentFederation": {}}
        with (
            patch.object(pipeline, "collect_values", return_value=collected),
            patch.object(pipeline, "_twin_configs", return_value=configs),
            patch.object(pipeline, "_load_strategy_handler", return_value=strategy),
            patch.object(pipeline, "publish_feedback"),
        ):
            pipeline.lambda_handler({"e": {"action": {"functionName": "experimentStrategy"}}}, context)
        return configs

    def test_strategy_reads_trigger_from_twin_configs_and_event_is_unchanged(self):
        context = SimpleNamespace(invoked_function_arn=
            "arn:aws:lambda:eu-central-1:123456789012:function:ExperimentFederatedStrategy_pipeline:TwinB_pipeline")
        seen = {}
        configs_holder = {}

        def strategy(values, ctx):
            seen["event"] = dict(values)
            seen["trigger"] = configs_holder["configs"].trigger()
            return {"messages": []}

        configs = load_twin_configs()
        configs_holder["configs"] = configs
        collected = {"ExperimentFederation": {"experimentStrategy": {"temperature": 25.0}}}
        with (
            patch.object(pipeline, "collect_values", return_value=collected),
            patch.object(pipeline, "_twin_configs", return_value=configs),
            patch.object(pipeline, "_load_strategy_handler", return_value=strategy),
            patch.object(pipeline, "publish_feedback"),
        ):
            pipeline.lambda_handler({"e": {"action": {"functionName": "experimentStrategy"}}}, context)

        self.assertEqual(collected, seen["event"])
        self.assertEqual({"twin": "TwinB", "strategy": "experimentStrategy"}, seen["trigger"])
        with self.assertRaises(RuntimeError):
            configs.trigger()

    def test_trigger_is_cleared_when_the_strategy_fails(self):
        def failing(values, ctx):
            raise ValueError("boom")
        configs = load_twin_configs()
        with (
            patch.object(pipeline, "collect_values", return_value={}),
            patch.object(pipeline, "_twin_configs", return_value=configs),
            patch.object(pipeline, "_load_strategy_handler", return_value=failing),
            patch.object(pipeline, "publish_feedback"),
        ):
            with self.assertRaises(ValueError):
                pipeline.lambda_handler({"e": {"action": {"functionName": "s"}}}, None)
        self.assertIsNone(configs._TRIGGER)

    def test_unqualified_invocation_has_no_twin(self):
        context = SimpleNamespace(invoked_function_arn=
            "arn:aws:lambda:eu-central-1:123456789012:function:ExperimentFederatedStrategy_pipeline")
        self.assertEqual({"twin": None, "strategy": "s"},
                         pipeline._trigger({"e": {"action": {"functionName": "s"}}}, context))


class TwinAliasTests(unittest.TestCase):
    def test_alias_name_matches_event_checker_permission(self):
        from domain.terraform import _twin_alias
        block = _twin_alias("ExperimentFederatedStrategy", "TwinA")
        self.assertIn('name             = "TwinA_pipeline"', block)
        self.assertIn("aws_lambda_function.ExperimentFederatedStrategy_pipeline.version", block)


class MessagesFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        with open(os.path.join(self.root.name, "federation.json"), "w", encoding="utf-8") as f:
            json.dump(FEDERATION, f)

    def publish(self, result):
        iot_client = Mock()
        with (
            patch.dict(os.environ, {"FEEDBACK_TYPE": "INTERNAL", "LAMBDA_TASK_ROOT": self.root.name}, clear=True),
            patch.object(feedback.boto3, "client", return_value=iot_client),
        ):
            feedback.publish_feedback(result)
        return iot_client

    def test_each_message_goes_to_its_topic(self):
        iot_client = self.publish({"messages": [
            {"topic": "TwinA/iot-data", "body": {"imFederated": "true"}},
            {"topic": "TwinB/iot-data", "body": json.dumps({"imFederated": "true"})},
        ]})
        topics = [c.kwargs["topic"] for c in iot_client.publish.call_args_list]
        self.assertEqual(["TwinA/iot-data", "TwinB/iot-data"], topics)
        self.assertEqual({"imFederated": "true"}, json.loads(iot_client.publish.call_args_list[1].kwargs["payload"]))

    def test_topic_outside_the_federation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not a feedback topic"):
            self.publish({"messages": [{"topic": "TwinX/iot-data", "body": {}}]})

    def test_plain_result_needs_feedback_topic_when_only_topics_are_given(self):
        with self.assertRaisesRegex(ValueError, "return 'messages'"):
            self.publish({"imFederated": "true"})


if __name__ == "__main__":
    unittest.main()
