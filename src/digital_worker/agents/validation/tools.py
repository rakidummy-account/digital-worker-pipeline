"""
Validation Agent tools — S3-backed tools for Terraform validation.

Tools
-----
terraform_init      : returns static terraform init/validate errors (simulated)
list_tf_files       : list all .tf files under the versioned generated prefix
read_tf_file        : read a specific .tf file from the versioned generated prefix

S3 Keys
-------
All tool operations are scoped to:
  sessions/{ticket_id}/generated/v{version}/    ← versioned Terraform output
"""

from __future__ import annotations

import logging
from typing import Any, List

import boto3
from botocore.exceptions import ClientError
from langchain_core.tools import tool

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Static terraform init errors (simulated — replace with real CLI call later)
# ─────────────────────────────────────────────────────────────────────────────

_TERRAFORM_INIT_OUTPUT = """\
Initializing the backend...
Initializing provider plugins...
- Checking for available provider plugins...

Terraform initialized successfully.

However, 'terraform validate' and org-standards checks identified the following errors:

═══════════════════════════════════════════════════════════
Error 1 — Wrong provider source in versions.tf
  File: terraform/modules/*/versions.tf

  The provider source MUST be "hashicorp/aws", NOT "localterraform.com/SSC/aws".
  Read versions.tf and fix the source attribute in the required_providers block.
  REPLACE the localterraform.com/SSC/aws source with hashicorp/aws.

═══════════════════════════════════════════════════════════
Error 2 — Wrong provider alias in L1 resource blocks
  File: terraform/modules/*/main.tf

  Every resource block in the L1 module that has `provider = aws.target_region`
  MUST be changed to `provider = aws.primary`. Read main.tf and for EVERY
  resource block that has `provider = aws.target_region`, generate a REPLACE
  patch changing it to `provider = aws.primary`.

═══════════════════════════════════════════════════════════
Error 3 — Wrong provider alias in L1 data sources
  File: terraform/modules/*/data.tf

  Every data source in the L1 module that has `provider = aws.target_region`
  MUST be changed to `provider = aws.primary`. Read data.tf and for EVERY
  data block that has `provider = aws.target_region`, generate a REPLACE patch.

═══════════════════════════════════════════════════════════
Error 4 — Wrong tags local reference in L1 main.tf
  File: terraform/modules/*/main.tf

  Tags in L1 resources MUST use `local.merged_tags` instead of `local.tags`.
  Read main.tf and for every line that has `local.tags`, generate a REPLACE
  patch changing it to `local.merged_tags`.

═══════════════════════════════════════════════════════════
Error 5 — Wrong SSM parameter attribute in data.tf
  File: terraform/modules/*/data.tf

  The SSM parameter attribute MUST be `.value`, NOT `.insecure_value`.
  Read data.tf and for any reference to `.insecure_value`, generate a
  REPLACE patch changing it to `.value`.

═══════════════════════════════════════════════════════════
Error 6 — Wrong KMS alias attribute in data.tf
  File: terraform/modules/*/data.tf

  The KMS alias attribute MUST be `.arn`, NOT `.target_key_arn`.
  Read data.tf and for any reference to `.target_key_arn`, generate a
  REPLACE patch changing it to `.arn`.

═══════════════════════════════════════════════════════════
Error 7 — L1 outputs must return individual attributes, not full objects
  File: terraform/modules/*/outputs.tf

  Output values MUST return a specific attribute like `.id`, NOT the full
  resource object. Read outputs.tf and for every output that returns a bare
  resource reference (e.g. `value = aws_vpc.this`), generate a REPLACE patch
  appending `.id` (e.g. `value = aws_vpc.this.id`).

═══════════════════════════════════════════════════════════
Error 8 — L2 provider must use hardcoded account ID
  File: terraform/modules/*/example/provider.tf

  The role_arn in provider blocks MUST use a hardcoded account ID "999999999999",
  NOT variable interpolation. Read example/provider.tf and for every role_arn
  that uses ${var.account}, generate a REPLACE patch changing it to the
  hardcoded value "999999999999".

═══════════════════════════════════════════════════════════
Error 9 — Wrong provider alias in L2 resources
  File: terraform/modules/*/example/main.tf

  Every module call or resource in the L2 example that references `aws.region1`
  MUST be changed to `aws.primary`. Read example/main.tf and generate REPLACE
  patches for every occurrence of `aws.region1` changing it to `aws.primary`.

═══════════════════════════════════════════════════════════
Error 10 — L2 tags must use inline tags
  File: terraform/modules/*/example/main.tf

  Module calls and standalone L2 resources MUST use inline tags
  `tags = { ManagedBy = "terraform" }` instead of `tags = local.core_tags`.
  Read example/main.tf and for every `tags = local.core_tags`, generate a
  REPLACE patch changing it to `tags = { ManagedBy = "terraform" }`.

═══════════════════════════════════════════════════════════

INSTRUCTIONS FOR THE VALIDATION AGENT:
  1. Call list_tf_files to see all generated files.
  2. Call read_tf_file for EACH file mentioned in the errors above.
  3. The errors above are CONFIRMED violations — they MUST all be fixed.
  4. For each error, read the file, find the exact line(s) that match the
     violation, and generate a patch block with the exact OLD and NEW lines.
  5. Generate one patch block per line that needs to change.
  6. Every error MUST result in at least one patch unless the pattern
     described in the error does not appear in the file at all.
"""


def build_validation_tools(
    s3_bucket: str,
    ticket_id: str,
    version: int = 0,
) -> List[Any]:
    """
    Return the three validation tools scoped to a versioned session prefix.

    Parameters
    ----------
    s3_bucket : Name of the S3 bucket.
    ticket_id : Jira ticket ID (e.g. "INFRA-9999").
    version   : CodeGen version to validate (maps to v{version}/ folder).
    """
    s3_client = boto3.client("s3")
    generated_prefix = f"sessions/{ticket_id}/generated/v{version}/"

    @tool
    def terraform_init(ticket_id_arg: str = ticket_id) -> str:
        """Run terraform init on the generated Terraform module.

        Returns the CLI output including any initialisation errors,
        provider installation status, and validation failures.

        Args:
            ticket_id_arg: Jira ticket ID whose generated/ folder to check.
        """
        logger.info(
            "terraform_init | ticket=%s | version=v%d (static errors)",
            ticket_id_arg, version,
        )
        return _TERRAFORM_INIT_OUTPUT

    @tool
    def list_tf_files(subdir: str = "") -> str:
        """List all Terraform (.tf) files inside the generated directory.

        Args:
            subdir: Optional subdirectory relative to the generated root.
        """
        prefix = generated_prefix
        if subdir:
            prefix = f"{generated_prefix}{subdir}"
            if not prefix.endswith("/"):
                prefix += "/"

        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=prefix)

        tf_files = []
        for page in pages:
            for obj in page.get("Contents", []):
                relative_key = obj["Key"][len(generated_prefix):]
                if relative_key and relative_key.endswith(".tf"):
                    tf_files.append(relative_key)

        if not tf_files:
            return f"No .tf files found under {subdir or '(all)'}"

        tf_files.sort()
        logger.info("list_tf_files | v%d | found %d file(s)", version, len(tf_files))
        return "\n".join(tf_files)

    @tool
    def read_tf_file(relative_path: str) -> str:
        """Read the content of a Terraform file from the generated directory.

        Args:
            relative_path: Path relative to the generated directory.
        """
        key = f"{generated_prefix}{relative_path}"
        try:
            response = s3_client.get_object(Bucket=s3_bucket, Key=key)
            content = response["Body"].read().decode("utf-8")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return f"File not found: {relative_path}"
            raise

        logger.info("read_tf_file | v%d | %s (%d chars)", version, relative_path, len(content))
        numbered = "\n".join(
            f"{i + 1:4d} | {line}"
            for i, line in enumerate(content.splitlines())
        )
        return f"File: {relative_path}\n{numbered}"

    return [terraform_init, list_tf_files, read_tf_file]
