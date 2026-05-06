import boto3
import json
import logging
import traceback
from typing import Type, Optional
from types import SimpleNamespace
from pydantic import BaseModel
from opentelemetry import trace
from opentelemetry.trace import SpanKind, StatusCode
from config.settings import settings


# =========================
# LOGGING SETUP
# =========================

logger = logging.getLogger()
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)

# Module-level tracer — ADOT picks this up automatically at runtime
tracer = trace.get_tracer("bedrock.llm", "1.0.0")
# =========================
# JSON EXTRACTOR
# =========================

def extract_json(text: str):
    """
    Extract first valid JSON object from LLM output.
    Handles extra text before/after JSON.
    """
    try:
        start = text.find("{")
        end = text.rfind("}") + 1

        if start == -1 or end == -1:
            logger.warning("No JSON found in LLM output")
            return None

        return json.loads(text[start:end])

    except Exception:
        logger.error("Failed to parse JSON from LLM output")
        logger.error(traceback.format_exc())
        return None


# =========================
# LLM CLASS
# =========================

class BedrockLLM:
    def __init__(
        self,
        model_id: str = None,
        region: str = "us-east-2",
        temperature: float = 0.3,
        max_tokens: int = 1000,
    ):
        self.client = boto3.client("bedrock-runtime", region_name=settings.AWS_REGION)
        self.model_id = model_id or settings.MODEL_ID

        self.default_config = {
            "temperature": temperature if temperature is not None else settings.TEMPERATURE,
            "maxTokens": max_tokens if max_tokens is not None else settings.MAX_TOKENS,
        }

        logger.info(f"Initialized BedrockLLM with model_id={self.model_id}, region={settings.AWS_REGION}")

    def invoke(
        self,
        prompt: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ):
        """
        Basic LLM call returning raw text
        """

        config = {
            "temperature": temperature if temperature is not None else self.default_config["temperature"],
            "maxTokens": max_tokens if max_tokens is not None else self.default_config["maxTokens"],
        }
        
        # OTEL span — emits GenAI semantic convention attributes to CloudWatch
        with tracer.start_as_current_span(
            "bedrock.converse",
            kind=SpanKind.CLIENT,
        ) as span:
            # Standard GenAI semantic convention attributes
            # These are what CloudWatch uses to populate the LLM panel
            span.set_attribute("gen_ai.system", "aws.bedrock")
            span.set_attribute("gen_ai.request.model", self.model_id)
            span.set_attribute("gen_ai.request.temperature", config["temperature"])
            span.set_attribute("gen_ai.request.max_tokens", config["maxTokens"])
            span.set_attribute("gen_ai.operation.name", "chat")
            
            logger.info("Invoking Bedrock model")

            try:
                response = self.client.converse(
                    modelId=self.model_id,
                    messages=[
                        {
                            "role": "user",
                            "content": [{"text": prompt}]
                        }
                    ],
                    inferenceConfig=config
                )
                
                logger.info(f"RAW RESPONSE: {str(response)}")

                # replaced because unable to find text 
                content_blocks = response["output"]["message"]["content"]

                # Log the raw blocks so you can see exactly what the model returns
                logger.info(f"Raw content blocks from model: {content_blocks}")

                # Try standard "text" key first (Claude, most models)
                text_output = None
                for block in content_blocks:
                    if isinstance(block, dict):
                        if "text" in block:
                            text_output = block["text"]
                            break
                        # Some models nest text under "content" inside the block
                        elif "content" in block and isinstance(block["content"], str):
                            text_output = block["content"]
                            break

                if text_output is None:
                    raise ValueError(
                        f"Could not extract text from model response. "
                        f"Full content blocks: {content_blocks}"
                    )
                # Extract token usage from Bedrock response and attach to span
                usage = response.get("usage", {})
                input_tokens = usage.get("inputTokens", 0)
                output_tokens = usage.get("outputTokens", 0)

                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                span.set_attribute("gen_ai.usage.total_tokens", input_tokens + output_tokens)
                span.set_status(StatusCode.OK)

                logger.info(
                    f"Bedrock invocation successful | "
                    f"input_tokens={input_tokens} | output_tokens={output_tokens}"
                )

                return SimpleNamespace(content=text_output)

            except Exception as e:
                span.set_status(StatusCode.ERROR, str(e))
                span.record_exception(e)
                logger.error("Bedrock invoke failed")
                logger.error(traceback.format_exc())
                raise e


    def invoke_structured(
        self,
        prompt: str,
        response_model: Type[BaseModel],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ):
        """
        LLM call expecting structured JSON output
        """
        # ✅ Outer span marks this as a structured call, child of the invoke span
        with tracer.start_as_current_span(
            "bedrock.invoke_structured",
            kind=SpanKind.INTERNAL,
        ) as span:
            span.set_attribute("gen_ai.response_model", response_model.__name__)

            try:
                response = self.invoke(
                    prompt,
                    temperature=temperature,
                    max_tokens=max_tokens
                )
                
                # logger.info(f"RAW RESPONSE: {json.dumps(response, indent=2)}")
                

                text = response.content.strip()

                parsed = extract_json(text)
                
                #clamp value 
                if parsed and "review_score" in parsed:
                    parsed["review_score"] = max(0, min(10, int(parsed["review_score"])))

                if parsed is None:
                    logger.warning("Structured parsing returned None")
                    span.set_status(StatusCode.ERROR, "JSON parse returned None")
                    return None

                try:
                    result = response_model(**parsed)
                    span.set_status(StatusCode.OK)
                    return result
                except Exception:
                    logger.error("Pydantic validation failed")
                    logger.error(traceback.format_exc())
                    span.set_status(StatusCode.ERROR, "Pydantic validation failed")
                    return None

            except Exception as e:
                span.set_status(StatusCode.ERROR, str(e))
                span.record_exception(e)
                logger.error("invoke_structured failed")
                logger.error(traceback.format_exc())
                return None 