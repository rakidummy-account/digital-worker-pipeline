import boto3, json, time, re

client = boto3.client("bedrock-agentcore", region_name="us-east-2")

response = client.invoke_agent_runtime(
    agentRuntimeArn="arn:aws:bedrock-agentcore:us-east-2:365202715966:runtime/Identity_test_agent-gQUwPTDPnp",
    runtimeSessionId=f"IDENTITY-AGENT-GITHUB-REAUTH-001-{int(time.time())}",
    runtimeUserId="shraddheshbhalerao07@gmail.com",
    payload=json.dumps({"prompt": "GITHUB_AUTH_TRIGGER"}).encode("utf-8"),
    contentType="application/json",
    accept="application/json"
)

for chunk in response.get("response").iter_chunks():
    decoded = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
    print(decoded)
    # URL will print here — open it immediately