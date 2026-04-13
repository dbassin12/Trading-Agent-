#!/bin/bash
# setup.sh — Initialize the trading bot environment
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=== Trading Agent Setup ==="

# Check Python
if ! command -v python3 &> /dev/null; then
    echo "ERROR: python3 not found"
    exit 1
fi

echo "Python: $(python3 --version)"

# Create venv
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi

source .venv/bin/activate

# Install deps
echo "Installing dependencies..."
pip install -r requirements.txt
pip install -e ".[dev]"

# Check .env
if [ ! -f ".env" ]; then
    echo ""
    echo "WARNING: No .env file found!"
    echo "Copy .env.example to .env and fill in your API keys:"
    echo "  cp .env.example .env"
    echo "  # Then edit .env with your Alpaca paper trading keys"
    echo ""
    echo "Get Alpaca keys at: https://app.alpaca.markets"
    exit 1
fi

# Create data dirs
mkdir -p data/logs

echo ""
echo "Setup complete! Run with:"
echo "  source .venv/bin/activate"
echo "  python -m trading_agent.main"
