FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN python generate_scenarios.py && python make_sample_pdfs.py && python make_scanned_samples.py

ENV AP_DB_PATH=/tmp/invai.db INVAI_HOSTED_DEMO=1
EXPOSE 80
CMD ["sh", "-c", "exec streamlit run app.py --server.address 0.0.0.0 --server.port \"${PORT:-80}\" --server.headless true"]
