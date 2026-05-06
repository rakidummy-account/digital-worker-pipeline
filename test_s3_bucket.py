"""
Basic S3 bucket creation test.

Creates a uniquely-named bucket, verifies it exists, then deletes it.

Usage
-----
    python test_s3_bucket.py
    python test_s3_bucket.py --region us-west-2
    python test_s3_bucket.py --keep        # skip cleanup (leave bucket)
    python test_s3_bucket.py --bucket my-custom-name-123
"""

import argparse
import sys
import uuid

import boto3
from botocore.exceptions import ClientError


def create_bucket(s3, bucket_name: str, region: str) -> bool:
    """Create the bucket. Returns True on success."""
    try:
        if region == "us-east-1":
            # us-east-1 must NOT pass a LocationConstraint
            s3.create_bucket(Bucket=bucket_name)
        else:
            s3.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": region},
            )
        print(f"  [OK] Bucket created: {bucket_name}  (region={region})")
        return True
    except ClientError as e:
        print(f"  [FAIL] create_bucket: {e.response['Error']['Code']} — {e.response['Error']['Message']}")
        return False


def verify_bucket(s3, bucket_name: str) -> bool:
    """Verify bucket exists via head_bucket. Returns True on success."""
    try:
        s3.head_bucket(Bucket=bucket_name)
        print(f"  [OK] Bucket verified: {bucket_name} is accessible")
        return True
    except ClientError as e:
        print(f"  [FAIL] head_bucket: {e.response['Error']['Code']} — {e.response['Error']['Message']}")
        return False


def delete_bucket(s3, bucket_name: str) -> bool:
    """Delete the (empty) bucket. Returns True on success."""
    try:
        s3.delete_bucket(Bucket=bucket_name)
        print(f"  [OK] Bucket deleted: {bucket_name}")
        return True
    except ClientError as e:
        print(f"  [FAIL] delete_bucket: {e.response['Error']['Code']} — {e.response['Error']['Message']}")
        return False


def run_test(bucket_name: str, region: str, keep: bool) -> bool:
    print("=" * 60)
    print("  S3 Bucket Creation Test")
    print(f"  Bucket : {bucket_name}")
    print(f"  Region : {region}")
    print("=" * 60)

    s3 = boto3.client("s3", region_name=region)

    # Step 1: create
    print("\n[1] Creating bucket...")
    if not create_bucket(s3, bucket_name, region):
        return False

    # Step 2: verify
    print("\n[2] Verifying bucket exists...")
    verify_bucket(s3, bucket_name)

    # Step 3: cleanup
    if keep:
        print("\n[3] Skipping cleanup (--keep flag set)")
    else:
        print("\n[3] Cleaning up — deleting bucket...")
        delete_bucket(s3, bucket_name)

    print("\n" + "=" * 60)
    print("  Test complete")
    print("=" * 60)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="S3 bucket creation test")
    parser.add_argument("--bucket", default=f"stt-test-{uuid.uuid4().hex[:8]}",
                        help="Bucket name (default: auto-generated unique name)")
    parser.add_argument("--region", default="us-east-1",
                        help="AWS region (default: us-east-1)")
    parser.add_argument("--keep", action="store_true",
                        help="Skip bucket deletion after test")
    args = parser.parse_args()

    ok = run_test(bucket_name=args.bucket, region=args.region, keep=args.keep)
    sys.exit(0 if ok else 1)
