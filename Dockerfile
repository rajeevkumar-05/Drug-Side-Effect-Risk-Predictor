FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MEDICINE_RUNTIME_DIR=/app/.runtime
WORKDIR /app
COPY requirements-lock.txt ./
RUN pip install --no-cache-dir -r requirements-lock.txt && useradd --create-home explorer
COPY medicine_explorer ./medicine_explorer
COPY st_voice_component ./st_voice_component
COPY .streamlit ./.streamlit
COPY data ./data
COPY scripts/windows_ocr.ps1 ./scripts/windows_ocr.ps1
COPY app.py ./
RUN mkdir -p /app/.runtime && chown -R explorer:explorer /app/.runtime
USER explorer
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health',timeout=2)"
CMD ["python", "-m", "streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.headless=true"]
