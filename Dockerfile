# WhatConverts MCP server for Google Cloud Run / Docker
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

COPY whatconverts_mcp_server.py whatconverts_oauth.py whatconverts_api.py whatconverts_tools.py ./
COPY leads-dashboard.html setup.html test-accounts.html ./

# Credentials injected at runtime (Secret Manager on Cloud Run).
# WHATCONVERTS_API_TOKEN, WHATCONVERTS_API_SECRET
# Optional: WHATCONVERTS_ACCOUNT_ID, WHATCONVERTS_PROFILE_ID
# MCP_PUBLIC_URL must be set to the Cloud Run service URL for Claude OAuth.

EXPOSE 8080

CMD ["python", "whatconverts_mcp_server.py"]
