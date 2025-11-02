#!/bin/bash

# Set default log level if not provided
# Options: DEBUG, INFO, WARNING, ERROR
export LOG_LEVEL=${LOG_LEVEL:-INFO}

if [ -d ".venv" ]; then
    echo "Virtual environment already exists. Activating..."
    source .venv/bin/activate
else
    echo "Creating virtual environment..."
    python -m venv .venv
    source .venv/bin/activate
    pip install --upgrade pip
    pip install -r requirements.txt
    playwright install
fi

echo "Starting YouTube Downloader with log level: $LOG_LEVEL"
.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8087
