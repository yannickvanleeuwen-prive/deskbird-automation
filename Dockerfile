# Optional container image for running the automation locally or on your own
# infrastructure (e.g. to test interactively). The GitHub Actions workflows do
# NOT use this image; they install dependencies directly for faster, simpler
# runs. Build: docker build -t deskbird-automation .
# Run:   docker run --rm --env-file .env deskbird-automation --rule tuesday

FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY pyproject.toml ./

ENV PYTHONPATH=/app/src
ENV TZ=Europe/Amsterdam

ENTRYPOINT ["python", "-m", "deskbird_automation.main"]
CMD ["--rule", "all"]
