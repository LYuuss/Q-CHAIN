ARG PYTHON_IMAGE=python:3.11-slim
FROM ${PYTHON_IMAGE}

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt constraints-ci.txt ./

RUN pip install --no-cache-dir -c constraints-ci.txt -r requirements.txt && pip check

COPY src ./src

EXPOSE 5000

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=10 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=2)"

CMD ["python3", "src/node.py", "--host", "0.0.0.0", "--port", "5000"]
