import boto3
import json
import time
import re

client = boto3.client("bedrock-agentcore", region_name="us-east-2")

session_id = f"JIRA-AGENT001-FULL-AUTH-{int(time.time())}"
print(f"Using session: {session_id}")

response = client.invoke_agent_runtime(
    agentRuntimeArn="arn:aws:bedrock-agentcore:us-east-2:365202715966:runtime/Identity_test_agent-gQUwPTDPnp",
    runtimeSessionId=session_id,
    runtimeUserId="shraddheshbhalerao07@gmail.com",
    payload=json.dumps({"prompt": "JIRA_AUTH_TRIGGER"}).encode("utf-8"),
    contentType="application/json",
    accept="application/json"
)

# Read stream chunk by chunk
full_response = ""
stream = response.get("response")

print("Reading stream...")
for chunk in stream.iter_chunks():
    decoded = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
    full_response += decoded
    print("CHUNK:", decoded)  # print each chunk as it arrives

print("\n--- FULL RESPONSE ---")
print(full_response)

# Extract URL
urls = re.findall(r'https://[^\s"\'\\]+', full_response)
auth_urls = [u for u in urls if "auth" in u or "authorize" in u or "oauth" in u]

if auth_urls:
    print("\n" + "="*60)
    print("OPEN THIS URL IN YOUR BROWSER:")
    print("="*60)
    print(auth_urls[-1])
    print("="*60)
else:
    print("\nNo auth URL found in response.")