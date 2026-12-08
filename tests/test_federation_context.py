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


class PipelineContextTests(unittest.TestCase):
    def test_strategy_gets_twins_topics_and_trigger(self):
        event = {"e": {"action": {"functionName": "experimentStrategy"}}}
        context = SimpleNamespace(invoked_function_arn=
            "arn:aws:lambda:eu-central-1:123456789012:function:ExperimentFederatedStrategy_pipeline:TwinB_pipeline")
        strategy_handler = Mock(return_value={"messages": []})

        with (
            patch.object(pipeline, "collect_values", return_value={"ExperimentFederation": {}}),
            patch.object(pipeline, "_federation", return_value=FEDERATION),
            patch.object(pipeline, "_load_strategy_handler", return_value=strategy_handler),
            patch.object(pipeline, "publish_feedback"),
        ):
            pipeline.lambda_handler(event, context)

        values = strategy_handler.call_args[0][0]
        self.assertEqual(["TwinA", "TwinB"], values["twins"])
        self.assertEqual({"twin": "TwinB", "strategy": "experimentStrategy"}, values["trigger"])
        self.assertEqual("TwinB/iot-data", values["topics"][values["trigger"]["twin"]])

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
