#!/usr/bin/env bash
# Stop your EC2 instance (saves cost; Assignment 18).
#
# Prerequisites: same as start-ec2.sh

set -euo pipefail

INSTANCE_ID="${INSTANCE_ID:-}"
REGION="${AWS_DEFAULT_REGION:-ap-south-1}"

if [[ -z "${INSTANCE_ID}" ]]; then
  echo "Set INSTANCE_ID to your EC2 instance id, e.g."
  echo "  export INSTANCE_ID=i-0abc123def456789"
  echo "  ./scripts/stop-ec2.sh"
  exit 1
fi

echo "Stopping instance ${INSTANCE_ID} in ${REGION}..."
aws ec2 stop-instances --region "${REGION}" --instance-ids "${INSTANCE_ID}"
aws ec2 wait instance-stopped --region "${REGION}" --instance-ids "${INSTANCE_ID}"
echo "Instance is stopped."
