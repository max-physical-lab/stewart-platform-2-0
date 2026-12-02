#!/bin/sh
# sh deploy/cloud/up.sh: validate and deploy (or update) the cloud stack. Idempotent. The only deploy path: MaxvCpus comes from
# SP2_CLOUD_MAX_VCPUS (default 32); down.sh parks the stack by deploying MaxvCpus=0 through here, so maxvCpus has one owner.
# SP2_CLOUD_ALERT_EMAIL is the address the spend guard's budget action notifies (the template has no default for it).
set -eu
cd "$(dirname "$0")"
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
REGION=ap-northeast-1
: "${SP2_CLOUD_ALERT_EMAIL:?set SP2_CLOUD_ALERT_EMAIL to the budget alert address}"
aws cloudformation validate-template --region "$REGION" --template-body file://batch.yaml >/dev/null
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" --template-file batch.yaml \
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset \
    --tags lab=max-physical-lab --parameter-overrides "MaxvCpus=${SP2_CLOUD_MAX_VCPUS:-32}" "JobTimeoutSeconds=${SP2_CLOUD_JOB_TIMEOUT_S:-3600}" \
    "AlertEmail=$SP2_CLOUD_ALERT_EMAIL"
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" --query 'Stacks[0].Outputs' --output table
