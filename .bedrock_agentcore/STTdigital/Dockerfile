FROM public.ecr.aws/docker/library/python:3.11-slim

WORKDIR /app

# Install dependencies first (layer cached unless requirements.txt changes)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY src/           src/
COPY validation/    validation/
COPY agentcore_app.py .

ENV PYTHONPATH=/app/src
ENV S3_STATE_BUCKET=digital-worker-data-365202715966
ENV AWS_DEFAULT_REGION=us-east-2
# Set GITHUB_TOKEN at deploy time: docker run -e GITHUB_TOKEN=ghp_xxx ...
# Or set it in AgentCore runtime environment configuration

# AgentCore runtime listens on 8080
EXPOSE 8080

CMD ["python", "agentcore_app.py"]
