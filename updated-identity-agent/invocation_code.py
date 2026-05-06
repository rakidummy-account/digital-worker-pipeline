import boto3
import json
import time

client = boto3.client("bedrock-agentcore", region_name="us-east-2")
session_id = f"IDENTITY-AGENT-RUN-001-20260413{int(time.time())}"

response = client.invoke_agent_runtime(
    agentRuntimeArn="arn:aws:bedrock-agentcore:us-east-2:365202715966:runtime/Identity_test_agent-gQUwPTDPnp",
    runtimeSessionId=session_id,
    runtimeUserId="shraddheshbhalerao07@gmail.com",
    payload=json.dumps({"prompt": "KAN-27"}).encode("utf-8"),
    contentType="application/json",
    accept="application/json"
)

raw_bytes = b""
for chunk in response.get("response").iter_chunks():
    if isinstance(chunk, bytes):
        raw_bytes += chunk
    else:
        raw_bytes += chunk.encode("utf-8")

full_response = raw_bytes.decode("utf-8", errors="replace")

print("\n--- FULL RESPONSE ---")
try:
    parsed = json.loads(full_response)
    print(json.dumps(parsed, indent=2))
except json.JSONDecodeError:
    print(full_response)