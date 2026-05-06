FROM public.ecr.aws/docker/library/python:3.11-slim

WORKDIR /app

# Install dependencies first (layer cached unless requirements.txt changes)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY src/           src/
COPY data/          data/
COPY agentcore_app.py .

ENV PYTHONPATH=/app/src

# AgentCore runtime listens on 8080
EXPOSE 8080

CMD ["python", "agentcore_app.py"]
