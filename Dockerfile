
FROM eclipse-temurin:21-jre-jammy

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        python3 \
        python3-pip \
        ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .

RUN python3 -m pip install --no-cache-dir \
    -r requirements.txt

COPY src/ ./src/
COPY hl7/ ./hl7/
COPY tests/ ./tests/
COPY tools/ ./tools/

RUN mkdir -p /app/output

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

CMD ["python3", "-c", "print('HL7-to-FHIR container ready')"]
