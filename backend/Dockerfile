FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml requirements.lock ./
COPY app/ ./app/
# Normalize copied permissions before installing or running code from /app.
RUN chmod 0644 pyproject.toml requirements.lock \
    && chmod -R u=rwX,go=rX app \
    && python -m pip install --no-cache-dir --constraint requirements.lock .

RUN groupadd --gid 10001 whichway \
    && useradd --uid 10001 --gid whichway --no-create-home whichway \
    && install -d -o whichway -g whichway /var/lib/which-way/artifacts /var/lib/which-way/private

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/health', timeout=2).close()"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
