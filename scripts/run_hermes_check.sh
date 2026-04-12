#!/bin/bash
# run_hermes_check.sh — Check if enough unreviewed scored debates exist for Hermes
# Runs daily at 8 PM ET. Exit 0 = threshold met (Hermes should review). Exit 1 = not yet.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DB="$PROJECT_DIR/data/scorekeeper.db"
THRESHOLD="${HERMES_REVIEW_THRESHOLD:-10}"

if [ ! -f "$DB" ]; then
    echo "No scorekeeper DB yet"
    exit 1
fi

UNREVIEWED=$(sqlite3 "$DB" "SELECT COUNT(*) FROM debates WHERE outcome IS NOT NULL AND hermes_reviewed = 0")

echo "Unreviewed scored debates: $UNREVIEWED (threshold: $THRESHOLD)"

if [ "$UNREVIEWED" -ge "$THRESHOLD" ]; then
    echo "Threshold met — Hermes should review"
    exit 0
else
    echo "Below threshold — skipping"
    exit 1
fi
