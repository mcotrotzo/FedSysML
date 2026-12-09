import io
import json
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
from tests import support  # noqa: F401
from domain import deployment


TARGET = {
    "name": "TwinC",
    "region": "eu-central-1",
    "workspace_id": "TwinC-workspace",
    "hot_reader_arn": "arn:aws:lambda:eu-central-1:123456789012:function:TwinC-hot-reader",
}


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Mock()
        self.reader = Mock()
        self.session = Mock()
        clients = {"iottwinmaker": self.workspace, "lambda": self.reader}
        self.session.client.side_effect = lambda service, **kwargs: clients[service]

    def test_reads_workspace_and_hot_reader(self):
        deployment.verify_deployments([TARGET], self.session)
        self.workspace.get_workspace.assert_called_once_with(workspaceId=TARGET["workspace_id"])
        self.reader.get_function_configuration.assert_called_once_with(
            FunctionName=TARGET["hot_reader_arn"]
        )

    def test_missing_workspace_stops_the_check(self):
        self.workspace.get_workspace.side_effect = ClientError(
            {"Error": {"Code": "ResourceNotFoundException"}}, "GetWorkspace"
        )
        with self.assertRaisesRegex(RuntimeError, "TwinC has no deployed workspace"):
            deployment.verify_deployments([TARGET], self.session)
        self.reader.get_function_configuration.assert_not_called()

    def test_missing_hot_reader_and_access_denied_are_distinct(self):
        for code, message in (
            ("ResourceNotFoundException", "TwinC has no deployed hot reader"),
            ("AccessDeniedException", "TwinC: AccessDeniedException"),
        ):
            with self.subTest(code=code):
                self.reader.get_function_configuration.side_effect = ClientError(
                    {"Error": {"Code": code}}, "GetFunctionConfiguration"
                )
                with self.assertRaisesRegex(RuntimeError, message):
                    deployment.verify_deployments([TARGET], self.session)

    def test_terraform_external_program_returns_status_for_success(self):
        request = json.dumps({"targets": json.dumps([TARGET]), "apply_clock": "ignored"})
        output = io.StringIO()
        with (
            patch.object(deployment.sys, "stdin", io.StringIO(request)),
            patch.object(deployment.sys, "stdout", output),
            patch.object(deployment, "verify_live") as check,
        ):
            deployment.verify_external()

        check.assert_called_once_with([TARGET])
        self.assertEqual("ok", json.loads(output.getvalue())["status"])

    def test_terraform_external_program_reports_failure_for_precondition(self):
        request = json.dumps({"targets": json.dumps([TARGET])})
        output = io.StringIO()
        with (
            patch.object(deployment.sys, "stdin", io.StringIO(request)),
            patch.object(deployment.sys, "stdout", output),
            patch.object(deployment, "verify_live", side_effect=RuntimeError("TwinC missing")),
        ):
            deployment.verify_external()

        self.assertEqual(
            {"status": "failed", "message": "FedSysML: TwinC missing"},
            json.loads(output.getvalue()),
        )
