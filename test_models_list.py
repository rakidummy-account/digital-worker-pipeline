import boto3
import json

def can_invoke_model(client, model_id):
    try:
        # Minimal payloads depending on model family
        if "amazon.titan" in model_id:
            body = json.dumps({
                "inputText": "Hello"
            })

        elif "anthropic" in model_id:
            body = json.dumps({
                "messages": [{"role": "user", "content": "Hello"}],
                "max_tokens": 5,
                "anthropic_version": "bedrock-2023-05-31"
            })

        elif "meta.llama" in model_id:
            body = json.dumps({
                "prompt": "Hello",
                "max_gen_len": 5
            })

        else:
            # Generic fallback
            body = json.dumps({"inputText": "Hello"})

        client.invoke_model(
            modelId=model_id,
            body=body
        )

        return True

    except Exception as e:
        return False


def list_usable_models():
    client = boto3.client("bedrock")
    runtime = boto3.client("bedrock-runtime")

    response = client.list_foundation_models()
    models = response.get("modelSummaries", [])

    usable_models = []

    print(f"\nChecking {len(models)} models...\n")

    for model in models:
        model_id = model.get("modelId")

        print(f"Testing: {model_id} ... ", end="")

        if can_invoke_model(runtime, model_id):
            print("✅")
            usable_models.append(model_id)
        else:
            print("❌")

    print("\n=== Usable Models ===\n")
    for m in usable_models:
        print(m)

    return usable_models


if __name__ == "__main__":
    list_usable_models()