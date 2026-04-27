"""
Test which Claude inference profiles are available in your Bedrock account.
Uses the Converse API (same as ChatBedrockConverse) for accurate results.

Usage:
    python test_claude_models.py
"""

import boto3
from botocore.exceptions import ClientError

AWS_REGION = "us-east-1"

PROFILES_TO_CHECK = [
    "us.anthropic.claude-opus-4-7-v1",
    "us.anthropic.claude-opus-4-6-v1",
    "us.anthropic.claude-opus-4-5-v1",
    "us.anthropic.claude-sonnet-4-5-v1",
    "us.anthropic.claude-haiku-4-5-20251001",
    "us.meta.llama3-3-70b-instruct-v1:0",  # current model — baseline check
]


def check_profile(client, profile_id: str) -> tuple[bool, str]:
    """Invoke the model with a minimal message via the Converse API."""
    try:
        client.converse(
            modelId=profile_id,
            messages=[{"role": "user", "content": [{"text": "Hi"}]}],
            inferenceConfig={"maxTokens": 10},
        )
        return True, "OK"
    except ClientError as e:
        code = e.response["Error"]["Code"]
        msg = e.response["Error"]["Message"]
        return False, f"{code}: {msg}"
    except Exception as e:
        return False, str(e)


def main() -> None:
    print("=" * 65)
    print("  Bedrock Claude Model Availability Check")
    print(f"  Region: {AWS_REGION}")
    print("=" * 65)

    client = boto3.client("bedrock-runtime", region_name=AWS_REGION)

    available = []
    for profile_id in PROFILES_TO_CHECK:
        ok, detail = check_profile(client, profile_id)
        status = "AVAILABLE   ✓" if ok else "unavailable ✗"
        print(f"\n  [{status}]  {profile_id}")
        if not ok:
            print(f"              {detail}")
        else:
            available.append(profile_id)

    print("\n" + "=" * 65)
    if available:
        print(f"\n  Recommended model to use in run_planner.py:")
        print(f"    MODEL_ID = \"{available[0]}\"")
    else:
        print("\n  No models available — check your AWS credentials and Bedrock access.")
    print()


if __name__ == "__main__":
    main()
