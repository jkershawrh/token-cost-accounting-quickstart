FROM registry.access.redhat.com/ubi9/python-312:9.6

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/meter.py src/pricing.yaml ./

USER 1001
EXPOSE 8080
ENV METER_CONFIG=/app/pricing.yaml
CMD ["python3", "-u", "meter.py"]
