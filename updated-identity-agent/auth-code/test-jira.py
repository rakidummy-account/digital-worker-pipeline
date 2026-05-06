# test_jira_invoke.py
import boto3
import json
import time

client = boto3.client("bedrock-agentcore", region_name="us-east-2")

session_id = f"AGENT-FINAL-JIRA-TEST-{int(time.time())}-000001"
print(f"Using session: {session_id}")

response = client.invoke_agent_runtime(
    agentRuntimeArn="arn:aws:bedrock-agentcore:us-east-2:365202715966:runtime/Identity_test_agent-gQUwPTDPnp",
    runtimeSessionId=session_id,
    runtimeUserId="shraddheshbhalerao07@gmail.com",
    payload=json.dumps({"prompt": "JIRA_TEST_SCOPES"}).encode("utf-8"),
    contentType="application/json",
    accept="application/json"
)

full_response = ""
for chunk in response.get("response").iter_chunks():
    decoded = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
    full_response += decoded
    print("CHUNK:", decoded)

print("\n--- FULL RESPONSE ---")
print(full_response)