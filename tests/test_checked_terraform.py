"""Regression tests for the deployment checks in generated Terraform."""

from pathlib import Path
import tempfile
import unittest

from tests.test_terraform import create_strategy_source, federation_config, new_strategy
from domain.terraform import TerraformConfig


class GeneratedDeploymentCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        strategy = new_strategy("CombinedStrategy", create_strategy_source(root))
        self.output = root / "custom output"
        main_tf = self.output / "main.tf"
        TerraformConfig(federation_config([strategy]), twin_configs=[]).generate(str(main_tf))
        self.terraform = main_tf.read_text(encoding="utf-8")

    def test_plan_and_apply_use_separate_data_reads(self):
        plan = self.terraform.split('data "external" "twin_deployments_at_plan" {', 1)[1]
        plan, apply = plan.split('data "external" "twin_deployments_at_apply" {', 1)
        self.assertNotIn("timestamp()", plan)
        self.assertIn("apply_clock = timestamp()", apply)
        self.assertIn('"workspace_id": "Source-twinmaker"', plan)
        self.assertIn('"workspace_id": "Source-twinmaker"', apply)

    def test_iam_role_checks_both_results_as_preconditions(self):
        role = self.terraform.split('resource "aws_iam_role" "CombinedStrategy_pipeline_role" {', 1)[1]
        role = role.split('resource "aws_iam_role_policy"', 1)[0]
        self.assertEqual(2, role.count("precondition {"))
        for phase in ("plan", "apply"):
            self.assertIn(f'data.external.twin_deployments_at_{phase}.result.status == "ok"', role)
            self.assertIn(f"data.external.twin_deployments_at_{phase}.result.message", role)

    def test_probe_is_packaged_in_the_generated_directory(self):
        probe = self.output / ".build" / "federation_validation" / "deployment.py"
        self.assertTrue(probe.is_file())
        self.assertIn("${path.module}/.build/federation_validation", self.terraform)
