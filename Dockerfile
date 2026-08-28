# TikTok MCP server for Google Cloud Run / Docker
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MCP_TRANSPORT=http \
    HOST=0.0.0.0 \
    PORT=8080

COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY tiktok_mcp_server.py tiktok_oauth.py tiktok_api.py ./
COPY account-spend.html get-token.html test-accounts.html ./

# TikTok credentials injected at runtime (Secret Manager on Cloud Run).
# TIKTOK_APP_ID, TIKTOK_APP_SECRET, TIKTOK_ADVERTISER_ID, TIKTOK_ACCESS_TOKEN
# MCP_PUBLIC_URL must be set to the Cloud Run service URL for Claude OAuth.

EXPOSE 8080

CMD ["python", "tiktok_mcp_server.py"]
