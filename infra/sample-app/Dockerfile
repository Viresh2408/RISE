FROM python:3.12-slim
WORKDIR /srv
COPY main.py .
RUN pip install --no-cache-dir fastapi uvicorn && useradd --create-home --uid 10001 rise
USER 10001
EXPOSE 8001
CMD ["python", "main.py"]
