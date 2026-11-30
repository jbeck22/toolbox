FROM python:3.12-alpine
LABEL org.opencontainers.image.title="Toolbox" \
      org.opencontainers.image.description="Browsable catalog of installed Claude agents, skills, slash commands, plugins and MCP servers" \
      org.opencontainers.image.source="https://github.com/jbeck22/toolbox" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data PORT=8000 TOOLBOX_WEB_DIR=/app/web TOOLBOX_HOME=/tmp/toolbox
WORKDIR /app
COPY toolbox.py /app/toolbox.py
COPY web/ /app/web/
RUN mkdir -p /data
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD wget -qO- http://127.0.0.1:8000/api/health || exit 1
CMD ["python", "/app/toolbox.py", "server"]
