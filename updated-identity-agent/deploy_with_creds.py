import os
import sys
import subprocess
import boto3
from config.settings import settings


def run():
    print("--- Deployment with Local AWS Credentials ---")
    
    # 1. Get the Profile Name
    # .strip() is crucial because 'set VAR=VAL ' in Windows CMD includes the trailing space
    profile_name = settings.AWS_PROFILE_NAME.strip()
    region = settings.AWS_REGION.strip()
    print(f"Target Profile: '{profile_name}'")
    print(f"Target Region:  '{region}'")

    # 2. Extract Credentials using Boto3
    # Boto3 knows exactly how to read ~/.aws/credentials
    try:
        session = boto3.Session(profile_name=profile_name)
        creds = session.get_credentials()
        frozen_creds = creds.get_frozen_credentials()
        
        # EARLY CALCULATION: Get Account ID to construct bucket name
        try:
            sts_client = session.client('sts')
            account_id = sts_client.get_caller_identity()["Account"]
            bucket_name = f"bedrock-agentcore-codebuild-sources-{account_id}-{region}"
        except Exception as sts_err:
            print(f"[WARN] Could not fetch Account ID via STS: {sts_err}")
            # Fallback to hardcoded if STS fails (safe retry)
            account_id = "365202715966"
            bucket_name = "bedrock-agentcore-codebuild-sources-365202715966-us-east-2"

        # Inject into Environment
        env = os.environ.copy()
        # CRITICAL: Unset AWS_PROFILE to avoid "Ambiguous Credentials" error
        # because we are providing explicit keys below.
        if "AWS_PROFILE" in env:
            del env["AWS_PROFILE"]

        env["AWS_ACCESS_KEY_ID"] = frozen_creds.access_key
        env["AWS_SECRET_ACCESS_KEY"] = frozen_creds.secret_key
        if frozen_creds.token:
            env["AWS_SESSION_TOKEN"] = frozen_creds.token
        env["AWS_DEFAULT_REGION"] = region
        
        # Critical: Inject custom bucket for our patched library to pick up
        env["BEDROCK_AGENTCORE_CODEBUILD_SOURCE_BUCKET"] = bucket_name
        print(f"\n[INFO] Enforcing custom source bucket: {bucket_name}")
        
        print("[SUCCESS] Credentials extracted and injected into environment.")
        
    except Exception as e:
        print(f"[ERROR] Could not load profile '{profile_name}': {e}")
        print("Please check your .aws/credentials file.")
        return

    # Locate agentcore.exe
    script_dir = os.path.dirname(sys.executable)
    # On Windows it's .exe, on Linux it might be just 'agentcore'
    # We assume Windows since user is on Windows
    agentcore_exe = os.path.join(script_dir, "agentcore.exe")
    
    if not os.path.exists(agentcore_exe):
        print(f"[ERROR] Cannot find agentcore.exe at {agentcore_exe}")
        return

    # 3. Run AgentCore Configure
    # Check if config exists to avoid overwriting custom S3 settings
    config_path = os.path.join(os.getcwd(), ".bedrock_agentcore.yaml")
    if os.path.exists(config_path):
        print(f"\n>>> Verified: .bedrock_agentcore.yaml exists. Skipping 'configure' to preserve custom settings.")
    else:
        print(f"\n>>> Running: agentcore configure")
        cmd_config = [agentcore_exe, "configure", "--entrypoint", "agent_entrypoint.py"]
        if subprocess.call(cmd_config, env=env) != 0:
            print("[FAIL] Configuration failed.")
            return

    # --- S3 PRE-FLIGHT CHECK ---
    print("\n>>> Performing S3 Pre-flight Check...")
    try:
        s3 = session.client('s3')
        sts = session.client('sts')
        account_id = sts.get_caller_identity()["Account"]
        
        # Construct the bucket name (matches .bedrock_agentcore.yaml source_bucket)
        bucket_name = f"bedrock-agentcore-codebuild-sources-{account_id}-{region}"

        print(f"Target Bucket: {bucket_name}")

        try:
            s3.head_bucket(Bucket=bucket_name)
            print("   [OK] Bucket exists and is accessible.")
        except Exception as e:
            error_code = str(e)
            if "404" in error_code:
                print("   [INFO] Bucket does not exist. Attempting to create...")
                try:
                    if region == "us-east-1":
                        s3.create_bucket(Bucket=bucket_name)
                    else:
                        s3.create_bucket(
                            Bucket=bucket_name,
                            CreateBucketConfiguration={'LocationConstraint': region}
                        )
                    print("   [SUCCESS] Bucket created successfully.")
                except Exception as create_err:
                    print(f"   [FAIL] Could not create bucket: {create_err}")
            elif "403" in error_code:
                print("   [CRITICAL] Bucket exists but Access follows: FORBIDDEN (403).")
                print("   This means the bucket belongs to another stack or you lack permission.")
            else:
                print(f"   [WARN] Unexpected S3 error: {e}")
    except Exception as e:
        print(f"   [WARN] S3 Check failed (ignoring): {e}")

    # 4. Run AgentCore Deploy (Cloud)
    print(f"\n>>> Running: agentcore deploy (Remote Build)")
    cmd_deploy = [agentcore_exe, "deploy", "--auto-update-on-conflict"]
    
    # FIX: Patch the CodeBuild IAM Role Permissions
    # The existing role was created for the OLD bucket. We must add the NEW bucket to its policy.
    try:
        import hashlib
        import json
        
        # Calculate deterministic role name (matches library logic)
        # Agent Name is "AIRA" (hardcoded/known context)
        agent_name = "terraform_agent_03" 
        suffix = hashlib.sha256(agent_name.encode()).hexdigest()[:10].lower()
        role_name = f"AmazonBedrockAgentCoreSDKCodeBuild-{region}-{suffix}"
        
        iam = session.client("iam")
        print(f"\n>>> Patching IAM Role '{role_name}' for bucket access...")
        
        policy_doc = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:ListBucket"],
                    "Resource": [
                        f"arn:aws:s3:::{bucket_name}",
                        f"arn:aws:s3:::{bucket_name}/*"
                    ]
                }
            ]
        }
        
        iam.put_role_policy(
            RoleName=role_name,
            PolicyName="TempCustomBucketAccess",
            PolicyDocument=json.dumps(policy_doc)
        )
        print("   [SUCCESS] Attached 'TempCustomBucketAccess' policy to role.")
        print("   Waiting 10s for propagation...")
        import time
        time.sleep(10)
        
    except Exception as e:
        print(f"   [WARN] Failed to patch IAM role (might fail): {e}")

    try:
        subprocess.call(cmd_deploy, env=env)
    except KeyboardInterrupt:
        print("\n[STOP] Deployment validation stopped.")

if __name__ == "__main__":
    run()
