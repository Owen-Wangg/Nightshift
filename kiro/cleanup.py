"""
Delete the Kiro AgentCore runtime, its IAM role, and Identity resources.
Does NOT delete shared infra (VPC, S3 Files, S3 bucket, ECR repository); see
"Teardown" in the README for that.

Usage:
    python cleanup.py
    python cleanup.py --keep-identity   # Keep Token Vault credentials (reusable)
"""

import argparse
import json
import os
import sys
import time

import boto3


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Must match the names used in run.sh, git-credential-tokenvault and setup-secrets.ps1
WORKLOAD_NAME = "kiro-coding-agent"
CREDENTIAL_NAMES = ["kiro-api-key", "github-pat"]


def load_config() -> dict:
    config_path = os.path.join(SCRIPT_DIR, "runtime_config.json")
    try:
        with open(config_path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _is_not_found(error: Exception) -> bool:
    return "ResourceNotFoundException" in type(error).__name__ or "not found" in str(error).lower()


def destroy_identity(region: str):
    """
    Remove AgentCore Identity resources (workload identity + credential providers).
    Each credential provider holds an encrypted key in Secrets Manager;
    deleting it permanently removes the key.
    """
    session = boto3.Session(region_name=region)
    control = session.client("bedrock-agentcore-control", region_name=region)

    for name in CREDENTIAL_NAMES:
        try:
            control.delete_api_key_credential_provider(name=name)
            print(f"  Deleted credential provider: {name}")
        except Exception as e:
            if _is_not_found(e):
                print(f"  Credential provider not found: {name}")
            else:
                print(f"  Warning deleting credential provider {name}: {e}")

    try:
        control.delete_workload_identity(name=WORKLOAD_NAME)
        print(f"  Deleted workload identity: {WORKLOAD_NAME}")
    except Exception as e:
        if _is_not_found(e):
            print(f"  Workload identity not found: {WORKLOAD_NAME}")
        else:
            print(f"  Warning deleting workload identity: {e}")


def main():
    parser = argparse.ArgumentParser(description="Clean up Kiro AgentCore runtime")
    parser.add_argument(
        "--keep-identity",
        action="store_true",
        help="Keep Identity resources (workload + credential providers) for reuse",
    )
    args = parser.parse_args()

    config = load_config()
    if not config:
        print("No runtime_config.json found. Nothing to clean up.")
        sys.exit(0)

    agent_name = config["agent_name"]
    runtime_id = config["runtime_id"]
    region = config["region"]

    session = boto3.Session(region_name=region)
    control = session.client("bedrock-agentcore-control", region_name=region)
    iam = session.client("iam")

    print(f"Cleaning up: {agent_name}\n")

    # Delete runtime
    try:
        print(f"  Deleting runtime: {runtime_id}")
        control.delete_agent_runtime(agentRuntimeId=runtime_id)
        print("  Waiting for deletion...")
        time.sleep(30)
    except Exception as e:
        print(f"  Warning: {e}")

    # Delete IAM role
    role_name = f"agentcore-{agent_name}-{region}-role"
    try:
        policies = iam.list_role_policies(RoleName=role_name)
        for policy_name in policies.get("PolicyNames", []):
            iam.delete_role_policy(RoleName=role_name, PolicyName=policy_name)
        iam.delete_role(RoleName=role_name)
        print(f"  Deleted IAM role: {role_name}")
    except iam.exceptions.NoSuchEntityException:
        print(f"  IAM role not found: {role_name}")
    except Exception as e:
        print(f"  Warning: {e}")

    # Delete AgentCore Identity resources (Token Vault)
    if args.keep_identity:
        print("  Keeping Identity resources (--keep-identity)")
    else:
        print("  Destroying Identity resources...")
        destroy_identity(region)

    # Remove the generated runtime config. agent.config is a local, git-ignored file, so keep it.
    path = os.path.join(SCRIPT_DIR, "runtime_config.json")
    if os.path.exists(path):
        os.remove(path)

    print("\nDone. Shared infra (VPC, S3 Files, S3 bucket, ECR repository) was kept.")
    if not args.keep_identity:
        print("Identity resources destroyed. Recreate them with the workload-identity command in")
        print("README step 3, then run setup-secrets.ps1.")


if __name__ == "__main__":
    main()
