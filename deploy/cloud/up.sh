#!/bin/sh
# sh deploy/cloud/up.sh: validate and deploy (or update) the cloud stack. Idempotent; the stack parks at 0 vCPUs (down.sh).
set -eu
cd "$(dirname "$0")"
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
REGION=ap-northeast-1
aws cloudformation validate-template --region "$REGION" --template-body file://batch.yaml >/dev/null
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" --template-file batch.yaml \
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset \
    --tags lab=max-physical-lab --parameter-overrides "MaxvCpus=${SP2_CLOUD_MAX_VCPUS:-32}" "JobTimeoutSeconds=${SP2_CLOUD_JOB_TIMEOUT_S:-3600}"
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" --query 'Stacks[0].Outputs' --output table
