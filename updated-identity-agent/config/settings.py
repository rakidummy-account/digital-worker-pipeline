import os


class Settings:
    # AWS
    AWS_REGION = os.getenv("AWS_REGION", "us-east-2")
    AWS_PROFILE_NAME = os.getenv("AWS_PROFILE_NAME", "default")
    

    # Bedrock
    MODEL_ID = os.getenv("MODEL_ID", "openai.gpt-oss-120b-1:0")

    # LLM params
    TEMPERATURE = float(os.getenv("TEMPERATURE", "0.3"))
    MAX_TOKENS = int(os.getenv("MAX_TOKENS", "1000"))
    TOP_P = float(os.getenv("TOP_P", "0.9"))

    # Retry config
    MAX_RETRIES = int(os.getenv("MAX_RETRIES", "2"))
    SCORE_THRESHOLD = int(os.getenv("SCORE_THRESHOLD", "6"))


settings = Settings()