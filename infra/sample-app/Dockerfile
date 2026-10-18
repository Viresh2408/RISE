FROM python:3.12-slim
WORKDIR /srv
COPY main.py .
RUN pip install --no-cache-dir fastapi uvicorn
EXPOSE 8001
CMD ["python", "main.py"]
