#!/bin/bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ -f aws.env ]; then
  # shellcheck source=/dev/null
  set -a && source aws.env && set +a
fi

if [ -z "${INSTANCE_ID:-}" ]; then
  echo "Set INSTANCE_ID (e.g. copy aws.env.example to aws.env and edit)."
  exit 1
fi

echo "🛑 Stopping EC2 instance..."
aws ec2 stop-instances --instance-ids "$INSTANCE_ID"
echo "💰 Instance stopped - you're only paying for storage now!"