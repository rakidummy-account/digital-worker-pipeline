import boto3, json, time, re

client = boto3.client("bedrock-agentcore", region_name="us-east-2")
session_id = f"AGENT-FINAL-001-GITHUB-AUTH-{int(time.time())}"
print(f"Using session: {session_id}")

response = client.invoke_agent_runtime(
    agentRuntimeArn="arn:aws:bedrock-agentcore:us-east-2:365202715966:runtime/Identity_test_agent-gQUwPTDPnp",
    runtimeSessionId=session_id,
    runtimeUserId="febathomas202@gmail.com",  # ← new user
    payload=json.dumps({"prompt": "GITHUB_AUTH_TRIGGER"}).encode("utf-8"),
    contentType="application/json",
    accept="application/json"
)

full_response = ""
for chunk in response.get("response").iter_chunks():
    decoded = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
    full_response += decoded
    print("CHUNK:", decoded)

# Extract auth URL
urls = re.findall(r'https://[^\s"\'\\]+', full_response)
auth_urls = [u for u in urls if "github" in u or "authorize" in u or "oauth" in u]
if auth_urls:
    print("\n" + "="*60)
    print("OPEN THIS URL IN YOUR BROWSER:")
    print("="*60)
    print(auth_urls[-1])
    print("="*60)