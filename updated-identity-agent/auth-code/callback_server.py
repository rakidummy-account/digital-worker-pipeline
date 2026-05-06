import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from bedrock_agentcore.services.identity import IdentityClient, UserIdIdentifier

app = FastAPI()
identity_client = IdentityClient(region="us-east-2")

@app.get("/ping")
async def ping():
    return {"status": "success"}

@app.get("/callback")
async def callback(request: Request):
    params = dict(request.query_params)
    print(f"All params received: {params}", flush=True)

    session_id = params.get("session_id") or params.get("sessionId") or params.get("session_uri")

    if not session_id:
        return HTMLResponse(content=f"<h1>Missing session_id. Got: {params}</h1>", status_code=400)

    print(f"Session binding: session={session_id}", flush=True)

    try:
        identity_client.complete_resource_token_auth(
        session_uri=session_id,
        user_identifier=UserIdIdentifier(user_id="shraddheshbhalerao07@gmail.com"),  # ← new user
    )
        print("CompleteResourceTokenAuth SUCCESS", flush=True)
        return HTMLResponse(content="<h1>OAuth2 Success! You can close this tab.</h1>")
    except Exception as e:
        print(f"Error: {e}", flush=True)
        return HTMLResponse(content=f"<h1>Error: {e}</h1>", status_code=500)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=5000)