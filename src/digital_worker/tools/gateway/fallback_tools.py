"""
Hardcoded fallback tools for demo use when Docker / MCP server is unavailable.

These replicate the interface of the two MCP tools the CodeGen agent uses:
  - search_providers   : returns provider resource doc IDs for VPC-related resources
  - get_provider_details : returns full argument docs for each VPC resource type

Responses are fixed to cover the INFRA-9999 VPC use case.
"""

from __future__ import annotations

import logging

from langchain_core.tools import tool

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hardcoded provider doc IDs returned by search_providers
# ---------------------------------------------------------------------------

_PROVIDER_DOC_IDS: dict[str, str] = {
    "aws_vpc":                              "hashicorp/aws/latest/docs/resources/vpc",
    "aws_subnet":                           "hashicorp/aws/latest/docs/resources/subnet",
    "aws_internet_gateway":                 "hashicorp/aws/latest/docs/resources/internet_gateway",
    "aws_nat_gateway":                      "hashicorp/aws/latest/docs/resources/nat_gateway",
    "aws_eip":                              "hashicorp/aws/latest/docs/resources/eip",
    "aws_route_table":                      "hashicorp/aws/latest/docs/resources/route_table",
    "aws_route":                            "hashicorp/aws/latest/docs/resources/route",
    "aws_route_table_association":          "hashicorp/aws/latest/docs/resources/route_table_association",
    "aws_security_group":                   "hashicorp/aws/latest/docs/resources/security_group",
    "aws_vpc_security_group_ingress_rule":  "hashicorp/aws/latest/docs/resources/vpc_security_group_ingress_rule",
    "aws_vpc_security_group_egress_rule":   "hashicorp/aws/latest/docs/resources/vpc_security_group_egress_rule",
    "aws_flow_log":                         "hashicorp/aws/latest/docs/resources/flow_log",
    "aws_cloudwatch_log_group":             "hashicorp/aws/latest/docs/resources/cloudwatch_log_group",
    "aws_iam_role":                         "hashicorp/aws/latest/docs/resources/iam_role",
    "aws_iam_role_policy":                  "hashicorp/aws/latest/docs/resources/iam_role_policy",
}

# ---------------------------------------------------------------------------
# Hardcoded argument documentation returned by get_provider_details
# ---------------------------------------------------------------------------

_PROVIDER_DETAILS: dict[str, str] = {
    "hashicorp/aws/latest/docs/resources/vpc": """
Resource: aws_vpc
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  cidr_block (string) - The IPv4 CIDR block for the VPC (e.g. "10.0.0.0/16").

Optional:
  enable_dns_support    (bool)        - Whether DNS resolution is supported. Default: true.
  enable_dns_hostnames  (bool)        - Whether instances get public DNS hostnames. Default: false.
  instance_tenancy      (string)      - Tenancy of instances launched: "default", "dedicated", "host". Default: "default".
  ipv6_cidr_block       (string)      - IPv6 CIDR block provided by Amazon.
  tags                  (map(string)) - Map of tags to assign to the resource.

ATTRIBUTES REFERENCE
====================
  id             - ID of the VPC.
  arn            - Amazon Resource Name (ARN) of the VPC.
  main_route_table_id - ID of the main route table associated with this VPC.
  default_network_acl_id - ID of the default network ACL.
  default_security_group_id - ID of the default security group.
  dhcp_options_id - ID of the DHCP options set.
  owner_id        - ID of the AWS account that owns the VPC.
""",

    "hashicorp/aws/latest/docs/resources/subnet": """
Resource: aws_subnet
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  vpc_id     (string) - ID of the VPC in which to create the subnet.
  cidr_block (string) - The IPv4 CIDR block for the subnet.

Optional:
  availability_zone               (string)      - AZ where the subnet will be created (e.g. "us-east-1a").
  map_public_ip_on_launch         (bool)        - Whether instances get a public IP on launch. Default: false.
  assign_ipv6_address_on_creation (bool)        - Whether to assign IPv6 on launch. Default: false.
  ipv6_cidr_block                 (string)      - IPv6 CIDR block of the subnet.
  tags                            (map(string)) - Map of tags to assign to the resource.

ATTRIBUTES REFERENCE
====================
  id                   - ID of the subnet.
  arn                  - ARN of the subnet.
  availability_zone_id - AZ ID of the subnet.
  owner_id             - AWS account ID of the subnet owner.
""",

    "hashicorp/aws/latest/docs/resources/internet_gateway": """
Resource: aws_internet_gateway
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Optional:
  vpc_id (string)      - VPC ID to create the gateway in. NOTE: It's recommended to denote that the
                         aws_internet_gateway resource must be attached to the aws_vpc resource using a
                         depends_on meta-argument.
  tags   (map(string)) - Map of tags to assign to the resource.

ATTRIBUTES REFERENCE
====================
  id       - ID of the Internet Gateway.
  arn      - ARN of the Internet Gateway.
  owner_id - ID of the AWS account that owns the Internet Gateway.
""",

    "hashicorp/aws/latest/docs/resources/nat_gateway": """
Resource: aws_nat_gateway
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  subnet_id (string) - Subnet ID in which to place the gateway (must be a public subnet for public NAT).

Optional:
  allocation_id    (string)      - Allocation ID of the Elastic IP address for the gateway.
                                   Required when connectivity_type is "public".
  connectivity_type (string)     - Connectivity type: "public" (default) or "private".
  tags             (map(string)) - Map of tags to assign to the resource.

ATTRIBUTES REFERENCE
====================
  id                   - ID of the NAT Gateway.
  allocation_id        - Allocation ID of the Elastic IP address.
  network_interface_id - ENI ID of the NAT Gateway.
  private_ip           - Private IP address of the NAT Gateway.
  public_ip            - Public IP address of the NAT Gateway.
""",

    "hashicorp/aws/latest/docs/resources/eip": """
Resource: aws_eip
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Optional:
  domain            (string)      - Indicates if this EIP is for use in VPC. Set to "vpc" for NAT Gateway use.
  instance          (string)      - EC2 instance ID (optional, for EC2 association).
  network_interface (string)      - Network interface ID to associate with.
  tags              (map(string)) - Map of tags to assign to the resource.

ATTRIBUTES REFERENCE
====================
  id               - Contains the EIP allocation ID.
  public_ip        - Public IP address.
  private_ip       - Private IP address.
  allocation_id    - ID that AWS assigns to represent the allocation of the EIP.
  association_id   - ID representing the association of the EIP with an instance or network interface.
""",

    "hashicorp/aws/latest/docs/resources/route_table": """
Resource: aws_route_table
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  vpc_id (string) - VPC ID.

Optional:
  route  (set of object) - A list of route objects. Each route block supports:
    cidr_block                (string) - IPv4 CIDR block of the route destination.
    ipv6_cidr_block           (string) - IPv6 CIDR block of the route destination.
    gateway_id                (string) - ID of an Internet Gateway or Virtual Private Gateway.
    nat_gateway_id            (string) - ID of a NAT Gateway.
    egress_only_gateway_id    (string) - ID of an Egress Only Internet Gateway.
    transit_gateway_id        (string) - ID of an EC2 Transit Gateway.
    vpc_peering_connection_id (string) - ID of a VPC Peering Connection.
  tags   (map(string)) - Map of tags to assign to the resource.

NOTE: It is recommended to use individual aws_route resources instead of inline route blocks.

ATTRIBUTES REFERENCE
====================
  id       - ID of the routing table.
  arn      - ARN of the route table.
  owner_id - ID of the AWS account that owns the route table.
""",

    "hashicorp/aws/latest/docs/resources/route": """
Resource: aws_route
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  route_table_id (string) - ID of the routing table.

One of the following destination arguments is required:
  destination_cidr_block      (string) - IPv4 CIDR block of the route destination.
  destination_ipv6_cidr_block (string) - IPv6 CIDR block of the route destination.

One of the following target arguments is required:
  gateway_id                (string) - ID of an Internet Gateway or Virtual Private Gateway to route traffic through.
  nat_gateway_id            (string) - ID of a NAT Gateway.
  egress_only_gateway_id    (string) - ID of an Egress Only Internet Gateway (IPv6 only).
  transit_gateway_id        (string) - ID of an EC2 Transit Gateway.
  vpc_peering_connection_id (string) - ID of a VPC Peering Connection.
  network_interface_id      (string) - ID of a network interface.

ATTRIBUTES REFERENCE
====================
  id                          - Route Table ID and destination concatenated.
  destination_cidr_block      - IPv4 CIDR block of the destination.
  destination_ipv6_cidr_block - IPv6 CIDR block of the destination.
""",

    "hashicorp/aws/latest/docs/resources/route_table_association": """
Resource: aws_route_table_association
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  route_table_id (string) - ID of the routing table to associate with.

One of the following must be specified:
  subnet_id  (string) - Subnet ID to create an association.
  gateway_id (string) - Gateway ID to create an association.

ATTRIBUTES REFERENCE
====================
  id - ID of the association.
""",

    "hashicorp/aws/latest/docs/resources/security_group": """
Resource: aws_security_group
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Optional:
  name        (string)      - Name of the security group. If omitted, Terraform will assign a random, unique name.
  description (string)      - Security group description. Defaults to "Managed by Terraform".
  vpc_id      (string)      - VPC ID. Defaults to the region's default VPC.
  tags        (map(string)) - Map of tags to assign to the resource.

NOTE: For rule management, prefer aws_vpc_security_group_ingress_rule and
      aws_vpc_security_group_egress_rule resources over inline ingress/egress blocks.
      Mixing inline and resource-based rules is not supported.

ATTRIBUTES REFERENCE
====================
  id       - ID of the security group.
  arn      - ARN of the security group.
  owner_id - Owner ID.
""",

    "hashicorp/aws/latest/docs/resources/vpc_security_group_ingress_rule": """
Resource: aws_vpc_security_group_ingress_rule
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  security_group_id (string) - ID of the security group.
  ip_protocol       (string) - IP protocol name ("tcp", "udp", "icmp", "icmpv6") or number.
                               Use "-1" to allow all protocols.

Optional (one of the following source specifiers):
  cidr_ipv4                    (string) - IPv4 CIDR range.
  cidr_ipv6                    (string) - IPv6 CIDR range.
  referenced_security_group_id (string) - ID of the source security group.
  prefix_list_id               (string) - ID of the source prefix list.

Optional:
  from_port   (number)      - Start of port range. Required if ip_protocol is tcp, udp, or icmp.
  to_port     (number)      - End of port range. Required if ip_protocol is tcp, udp, or icmp.
  description (string)      - Description for the security group rule.
  tags        (map(string)) - Map of tags.

ATTRIBUTES REFERENCE
====================
  id            - ID of the security group rule.
  security_group_rule_id - ID of the security group rule (AWS-assigned).
  arn           - ARN of the security group rule.
""",

    "hashicorp/aws/latest/docs/resources/vpc_security_group_egress_rule": """
Resource: aws_vpc_security_group_egress_rule
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  security_group_id (string) - ID of the security group.
  ip_protocol       (string) - IP protocol name ("tcp", "udp", "icmp", "icmpv6") or number.
                               Use "-1" to allow all protocols (all traffic).

Optional (one of the following destination specifiers):
  cidr_ipv4                    (string) - IPv4 CIDR range.
  cidr_ipv6                    (string) - IPv6 CIDR range.
  referenced_security_group_id (string) - ID of the destination security group.
  prefix_list_id               (string) - ID of the destination prefix list.

Optional:
  from_port   (number)      - Start of port range. Required if ip_protocol is tcp, udp, or icmp.
  to_port     (number)      - End of port range. Required if ip_protocol is tcp, udp, or icmp.
  description (string)      - Description for the security group rule.
  tags        (map(string)) - Map of tags.

ATTRIBUTES REFERENCE
====================
  id            - ID of the security group rule.
  security_group_rule_id - ID of the security group rule (AWS-assigned).
  arn           - ARN of the security group rule.
""",

    "hashicorp/aws/latest/docs/resources/flow_log": """
Resource: aws_flow_log
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Optional (one target is required):
  vpc_id    (string) - VPC ID to attach the flow log to.
  subnet_id (string) - Subnet ID to attach the flow log to.
  eni_id    (string) - ENI ID to attach the flow log to.

Optional:
  iam_role_arn          (string)      - ARN of the IAM role that allows publishing to CloudWatch Logs.
                                         Required when log_destination_type is "cloud-watch-logs".
  log_destination       (string)      - ARN of the destination (CloudWatch log group ARN,
                                         S3 bucket ARN, or Kinesis Firehose ARN).
  log_destination_type  (string)      - Destination type: "cloud-watch-logs" (default), "s3",
                                         or "kinesis-data-firehose".
  traffic_type          (string)      - Type of traffic to capture: "ACCEPT", "REJECT", or "ALL".
  log_format            (string)      - Fields to include in the flow log record.
  max_aggregation_interval (number)   - Maximum interval in seconds: 60 or 600.
  tags                  (map(string)) - Map of tags.

ATTRIBUTES REFERENCE
====================
  id                - ID of the flow log.
  arn               - ARN of the flow log.
  log_group_name    - (CloudWatch only) Name of the CloudWatch log group.
""",

    "hashicorp/aws/latest/docs/resources/cloudwatch_log_group": """
Resource: aws_cloudwatch_log_group
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Optional:
  name              (string)      - Name of the log group. If omitted, Terraform will assign a random unique name.
  name_prefix       (string)      - Creates a unique name beginning with the specified prefix.
  retention_in_days (number)      - Days to retain log events. Possible values: 1, 3, 5, 7, 14, 30, 60, 90,
                                     120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288,
                                     3653, or 0 (never expire).
  kms_key_id        (string)      - ARN of the KMS Key for encrypting log data.
  skip_destroy      (bool)        - Whether to skip log group deletion on destroy. Default: false.
  tags              (map(string)) - Map of tags.

ATTRIBUTES REFERENCE
====================
  id  - Name of the log group.
  arn - ARN of the log group.
""",

    "hashicorp/aws/latest/docs/resources/iam_role": """
Resource: aws_iam_role
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  assume_role_policy (string) - Policy that grants an entity permission to assume the role (JSON).

Optional:
  name                 (string)      - Friendly name of the role. If omitted, Terraform will assign a random unique name.
  name_prefix          (string)      - Creates a unique name beginning with the specified prefix. Conflicts with name.
  description          (string)      - Description of the role.
  max_session_duration (number)      - Maximum session duration (seconds) between 3600 and 43200. Default: 3600.
  path                 (string)      - Path to the role. Default: "/".
  permissions_boundary (string)      - ARN of the policy used to set the permissions boundary.
  managed_policy_arns  (set(string)) - Set of ARNs of managed policies to attach.
  tags                 (map(string)) - Map of tags.

ATTRIBUTES REFERENCE
====================
  id           - Name of the role.
  arn          - ARN specifying the role.
  create_date  - Creation date of the IAM role.
  unique_id    - Stable and unique string identifying the role.
""",

    "hashicorp/aws/latest/docs/resources/iam_role_policy": """
Resource: aws_iam_role_policy
Provider: hashicorp/aws >= 5.0.0

ARGUMENT REFERENCE
==================
Required:
  role   (string) - IAM role to which to attach the policy (name or ID).
  policy (string) - Policy document as a JSON-formatted string.

Optional:
  name        (string) - Name of the role policy. If omitted, Terraform will assign a random unique name.
  name_prefix (string) - Creates a unique name beginning with the specified prefix. Conflicts with name.

ATTRIBUTES REFERENCE
====================
  id         - Combination of role name and policy name (role:name).
  role       - IAM role associated with this policy.
  name       - Name of the policy.
""",
}


# ---------------------------------------------------------------------------
# Fallback @tool implementations
# ---------------------------------------------------------------------------

@tool
def search_providers(service_slug: str, provider_name: str = "aws", namespace: str = "hashicorp") -> str:
    """
    Search for Terraform provider resources by service slug.

    Returns a list of matching resource types with their providerDocIDs.
    Use the providerDocID values with get_provider_details to fetch full argument docs.
    """
    slug = service_slug.lower().strip()

    # Resources to expose based on the slug — cover all VPC-related keywords
    _SLUG_MAP: dict[str, list[str]] = {
        "vpc": [
            "aws_vpc", "aws_subnet", "aws_internet_gateway", "aws_nat_gateway",
            "aws_eip", "aws_route_table", "aws_route", "aws_route_table_association",
            "aws_security_group", "aws_vpc_security_group_ingress_rule",
            "aws_vpc_security_group_egress_rule", "aws_flow_log",
            "aws_cloudwatch_log_group", "aws_iam_role", "aws_iam_role_policy",
        ],
        "subnet": ["aws_subnet", "aws_route_table_association"],
        "internet_gateway": ["aws_internet_gateway"],
        "igw": ["aws_internet_gateway"],
        "nat": ["aws_nat_gateway", "aws_eip"],
        "nat_gateway": ["aws_nat_gateway", "aws_eip"],
        "eip": ["aws_eip"],
        "route": ["aws_route_table", "aws_route", "aws_route_table_association"],
        "route_table": ["aws_route_table", "aws_route", "aws_route_table_association"],
        "security_group": [
            "aws_security_group", "aws_vpc_security_group_ingress_rule",
            "aws_vpc_security_group_egress_rule",
        ],
        "sg": [
            "aws_security_group", "aws_vpc_security_group_ingress_rule",
            "aws_vpc_security_group_egress_rule",
        ],
        "flow_log": ["aws_flow_log", "aws_cloudwatch_log_group", "aws_iam_role", "aws_iam_role_policy"],
        "flowlog": ["aws_flow_log", "aws_cloudwatch_log_group", "aws_iam_role", "aws_iam_role_policy"],
        "cloudwatch": ["aws_cloudwatch_log_group"],
        "iam": ["aws_iam_role", "aws_iam_role_policy"],
    }

    matched_resources = _SLUG_MAP.get(slug, list(_PROVIDER_DOC_IDS.keys()))
    used_fallback_map = slug not in _SLUG_MAP

    logger.info(
        "fallback:search_providers | slug=%s | matched=%d resource(s)%s",
        slug,
        len(matched_resources),
        " (default — slug not in map, returning all)" if used_fallback_map else "",
    )

    lines = [
        f"Provider: {namespace}/{provider_name}",
        f"Service slug: {slug}",
        f"Matching resources ({len(matched_resources)}):",
        "",
    ]
    for resource_type in matched_resources:
        doc_id = _PROVIDER_DOC_IDS.get(resource_type, f"hashicorp/aws/latest/docs/resources/{resource_type.removeprefix('aws_')}")
        lines.append(f"  resource_type : {resource_type}")
        lines.append(f"  providerDocID : {doc_id}")
        lines.append("")

    return "\n".join(lines)


@tool
def get_provider_details(providerDocID: str) -> str:
    """
    Fetch full argument documentation for a Terraform provider resource.

    Pass the providerDocID returned by search_providers.
    Returns argument names, types, whether required/optional, and descriptions.
    """
    details = _PROVIDER_DETAILS.get(providerDocID)
    if details:
        logger.info("fallback:get_provider_details | exact match | providerDocID=%s", providerDocID)
        return details.strip()

    # Attempt a loose match by resource name suffix (e.g. ".../vpc" -> aws_vpc)
    suffix = providerDocID.rstrip("/").split("/")[-1]
    for doc_id, content in _PROVIDER_DETAILS.items():
        if doc_id.endswith(f"/{suffix}"):
            logger.info(
                "fallback:get_provider_details | loose match | requested=%s | matched=%s",
                providerDocID,
                doc_id,
            )
            return content.strip()

    logger.warning(
        "fallback:get_provider_details | no match found | providerDocID=%s",
        providerDocID,
    )
    return (
        f"No documentation found for providerDocID: {providerDocID}\n"
        "Available providerDocIDs:\n"
        + "\n".join(f"  {k}" for k in _PROVIDER_DETAILS)
    )


def build_fallback_tools() -> list:
    """Return the two hardcoded fallback tools as a list."""
    tools = [search_providers, get_provider_details]
    logger.info(
        "Fallback tools loaded | source=hardcoded | tools=%s",
        [t.name for t in tools],
    )
    return tools
