"""
Fetch real Terraform provider docs via MCP server for Lambda and VPC resources.
Saves output to data/tf_docs/ for analysis.
"""
import asyncio
import json
from pathlib import Path

RESOURCES = {
    "lambda": [
        "lambda_function",
        "lambda_alias",
        "lambda_permission",
        "lambda_event_source_mapping",
        "lambda_function_event_invoke_config",
        "lambda_function_recursion_config",
    ],
    "vpc": [
        "vpc",
        "subnet",
        "internet_gateway",
        "nat_gateway",
        "eip",
        "route_table",
        "route",
        "route_table_association",
        "security_group",
        "vpc_security_group_ingress_rule",
        "vpc_security_group_egress_rule",
        "flow_log",
        "cloudwatch_log_group",
        "iam_role",
        "iam_role_policy",
    ],
}

MCP_CONFIG = {
    "terraform-docs": {
        "command": "docker",
        "args": ["run", "--rm", "-i", "hashicorp/terraform-mcp-server:0.4.0"],
        "transport": "stdio",
    }
}

OUT_DIR = Path("data/tf_docs")
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def main():
    from langchain_mcp_adapters.client import MultiServerMCPClient

    client = MultiServerMCPClient(MCP_CONFIG)
    tools = await client.get_tools()
    tool_map = {t.name: t for t in tools}

    search = tool_map["search_providers"]
    details = tool_map["get_provider_details"]

    all_results = {}

    for group, slugs in RESOURCES.items():
        print(f"\n=== {group.upper()} ===")
        group_results = {}

        for slug in slugs:
            print(f"  search_providers(service_slug={slug!r}) ...", end=" ", flush=True)
            try:
                search_result = await search.ainvoke({"service_slug": slug, "provider_name": "aws", "namespace": "hashicorp"})
                print("OK")
            except Exception as e:
                print(f"FAILED: {e}")
                group_results[slug] = {"search_error": str(e)}
                continue

            # normalise result to string regardless of return type
            if isinstance(search_result, list):
                raw_text = "\n".join(
                    item.get("text", str(item)) if isinstance(item, dict) else str(item)
                    for item in search_result
                )
            else:
                raw_text = str(search_result)

            # parse providerDocIDs from result
            doc_ids = []
            for line in raw_text.split("\n"):
                if "providerDocID" in line or "provider_doc_id" in line.lower():
                    doc_id = line.split(":", 1)[-1].strip()
                    if doc_id:
                        doc_ids.append(doc_id)

            print(f"    found {len(doc_ids)} doc(s): {doc_ids[:3]}")

            resource_docs = {}
            for doc_id in doc_ids:
                print(f"    get_provider_details({doc_id!r}) ...", end=" ", flush=True)
                try:
                    doc_raw = await details.ainvoke({"providerDocID": doc_id})
                    if isinstance(doc_raw, list):
                        doc = "\n".join(
                            item.get("text", str(item)) if isinstance(item, dict) else str(item)
                            for item in doc_raw
                        )
                    else:
                        doc = str(doc_raw)
                    resource_docs[doc_id] = doc
                    print("OK")
                except Exception as e:
                    resource_docs[doc_id] = f"ERROR: {e}"
                    print(f"FAILED: {e}")

            group_results[slug] = {
                "search_raw": raw_text,
                "details": resource_docs,
            }

        all_results[group] = group_results

        # save per-group
        out_file = OUT_DIR / f"{group}_docs.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(group_results, f, indent=2)
        print(f"  Saved: {out_file}")

    # save combined
    combined_file = OUT_DIR / "all_docs.json"
    with open(combined_file, "w", encoding="utf-8") as f:
        json.dump(all_results, f, indent=2)
    print(f"\nAll docs saved to: {combined_file}")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, "src")
    asyncio.run(main())