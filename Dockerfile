FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
COPY wheels/ /wheels/
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt && rm -rf /wheels
COPY server.py panel_auth.py agent_runtime.py agent_activity.py agent_memory.py mcp_runtime.py provisioning.py cdn.py remnawave_reference.py vpn_proxy.py index.html auth.html style.css app.js select-ui.js theme-init.js ./
COPY skills/ ./skills/
COPY vendor/ ./vendor/
RUN useradd --system --uid 10001 --create-home app && mkdir -p /data && chown -R app:app /app /data
USER 10001:10001
ENV DB_PATH=/data/data.sqlite3 PATH="/opt/codex/bin:/opt/codex/codex-path:${PATH}"
EXPOSE 8765
CMD ["python", "server.py"]
