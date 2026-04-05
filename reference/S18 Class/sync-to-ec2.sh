#!/bin/bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ -f aws.env ]; then
  # shellcheck source=/dev/null
  set -a && source aws.env && set +a
fi

if [ -z "${INSTANCE_ID:-}" ]; then
  echo "Set INSTANCE_ID (copy aws.env.example to aws.env and edit)."
  exit 1
fi
if [ -z "${KEY_FILE:-}" ]; then
  echo "Set KEY_FILE in aws.env to your .pem path."
  exit 1
fi

KEY_FILE="${KEY_FILE/#\~/$HOME}"
REMOTE_APP_DIR="${REMOTE_APP_DIR:-/home/ubuntu/my-app}"

IP=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
if [ -z "$IP" ] || [ "$IP" = "None" ]; then
  echo "No public IP (instance stopped or no public DNS?). Start it: ./start-ec2.sh"
  exit 1
fi
echo "📡 Found IP: $IP"

echo "📦 Syncing code to EC2 using scp..."

echo "📁 Creating archive..."
tar --exclude-from='.syncignore' -czf temp-sync.tar.gz .

echo "📤 Uploading to EC2..."
scp -i "$KEY_FILE" -o StrictHostKeyChecking=no temp-sync.tar.gz "ubuntu@$IP":~/

echo "📂 Extracting on EC2..."
ssh -i "$KEY_FILE" -o StrictHostKeyChecking=no "ubuntu@$IP" \
  "mkdir -p '$REMOTE_APP_DIR' && cd '$REMOTE_APP_DIR' && tar -xzf ~/temp-sync.tar.gz && rm ~/temp-sync.tar.gz"

rm temp-sync.tar.gz

echo "✅ Code sync complete!"
echo "🔗 SSH: ssh -i \"$KEY_FILE\" ubuntu@$IP"
