"""Live verification of the deployed twins referenced by a federation."""

import json
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def deployment_targets(config) -> list[dict[str, str]]:
    twins = {}
    for federation in config.fedTwinConfig.fedTwins:
        for strategy in federation.newStrategies:
            for twin in strategy.resolved_twins:
                twins[twin.name] = {
                    "name": twin.name,
                    "region": twin.region,
                    "workspace_id": twin.twinmaker_workspace_id,
                    "hot_reader_arn": twin.hot_reader_arn,
                }
    return list(twins.values())


def verify_deployments(targets: list[dict[str, str]], session) -> None:
    clients = {}
    for twin in targets:
        name = twin["name"]
        region = twin["region"]
        if not region or not twin["workspace_id"] or not twin["hot_reader_arn"]:
            raise RuntimeError(f"Twin {name} has an incomplete deployment export.")
        checks = (
            ("iottwinmaker", "get_workspace", "workspace", {"workspaceId": twin["workspace_id"]}),
            ("lambda", "get_function_configuration", "hot reader", {"FunctionName": twin["hot_reader_arn"]}),
        )
        for service, operation, label, arguments in checks:
            key = (service, region)
            try:
                if key not in clients:
                    clients[key] = session.client(service, region_name=region)
                getattr(clients[key], operation)(**arguments)
            except ClientError as error:
                code = error.response["Error"]["Code"]
                if code == "ResourceNotFoundException":
                    raise RuntimeError(f"Twin {name} has no deployed {label} in {region}.") from error
                raise RuntimeError(f"Cannot verify the {label} of Twin {name}: {code}.") from error
            except BotoCoreError as error:
                raise RuntimeError(
                    f"Cannot verify the {label} of Twin {name}: {type(error).__name__}."
                ) from error


def verify_live(targets: list[dict[str, str]]) -> None:
    if targets:
        verify_deployments(targets, boto3.Session())


def verify_external() -> None:
    try:
        request = json.load(sys.stdin)
        verify_live(json.loads(request["targets"]))
    except (BotoCoreError, RuntimeError, ValueError, KeyError) as error:
        result = {"status": "failed", "message": f"FedSysML: {error}"}
    else:
        result = {"status": "ok", "message": "All referenced twins are deployed."}
    json.dump(result, sys.stdout)
