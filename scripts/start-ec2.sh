#!/usr/bin/env bash
# Start your EC2 instance (Assignment 18).
#
# Prerequisites: AWS CLI configured (`aws configure`) or env vars:
#   AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION
#
# Set INSTANCE_ID to your instance (e.g. i-0123456789abcdef0).

set -euo pipefail

INSTANCE_ID="${INSTANCE_ID:-}"
REGION="${AWS_DEFAULT_REGION:-ap-south-1}"

if [[ -z "${INSTANCE_ID}" ]]; then
  echo "Set INSTANCE_ID to your EC2 instance id, e.g."
  echo "  export INSTANCE_ID=i-0abc123def456789"
  echo "  export AWS_DEFAULT_REGION=${REGION}"
  echo "  ./scripts/start-ec2.sh"
  exit 1
fi

echo "Starting instance ${INSTANCE_ID} in ${REGION}..."
aws ec2 start-instances --region "${REGION}" --instance-ids "${INSTANCE_ID}"
aws ec2 wait instance-running --region "${REGION}" --instance-ids "${INSTANCE_ID}"
echo "Instance is running."
aws ec2 describe-instances --region "${REGION}" --instance-ids "${INSTANCE_ID}" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
