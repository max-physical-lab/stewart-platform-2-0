#!/bin/sh
# sh deploy/cloud/up.sh: validate and deploy (or update) the cloud stack of the region in ./region (region.sh). Idempotent. The only deploy
# path: MaxvCpus comes from SP2_CLOUD_MAX_VCPUS (default 32); down.sh parks the stack by deploying MaxvCpus=0 through here, so maxvCpus has
# one owner. The stack runs in the region's default VPC, read from EC2.
# Only the home region's stack holds the spend guard, so only there: SP2_CLOUD_ALERT_EMAIL is the address the guard's budget action notifies,
# SP2_CLOUD_CREDIT_BALANCE_USD the AWS credit balance left (USD) it protects (neither has a default).
set -eu
cd "$(dirname "$0")"
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
. ./region.sh
vpc=$(aws ec2 describe-vpcs --region "$REGION" --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
subnets=$(aws ec2 describe-subnets --region "$REGION" --filters Name=default-for-az,Values=true --query 'Subnets[].SubnetId' --output text | tr -s '[:space:]' ',' | sed 's/,$//')
case "$vpc,$subnets" in vpc-*,subnet-*) ;; *) echo "up.sh: no default VPC with subnets in $REGION" >&2; exit 1 ;; esac
set -- "MaxvCpus=${SP2_CLOUD_MAX_VCPUS:-32}" "JobTimeoutSeconds=${SP2_CLOUD_JOB_TIMEOUT_S:-3600}" "VpcId=$vpc" "SubnetIds=$subnets"
if [ "$REGION" = "$HOME_REGION" ]; then
    : "${SP2_CLOUD_ALERT_EMAIL:?set SP2_CLOUD_ALERT_EMAIL to the budget alert address}"
    : "${SP2_CLOUD_CREDIT_BALANCE_USD:?set SP2_CLOUD_CREDIT_BALANCE_USD to the AWS credit balance left (USD), from the Billing console}"
fi
aws cloudformation validate-template --region "$REGION" --template-body file://batch.yaml >/dev/null
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" --template-file batch.yaml \
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset --tags lab=max-physical-lab --parameter-overrides "$@"
if [ "$REGION" = "$HOME_REGION" ]; then
    aws cloudformation deploy --region "$REGION" --stack-name "$STACK-guard" --template-file guard.yaml --no-fail-on-empty-changeset \
        --tags lab=max-physical-lab --parameter-overrides "AlertEmail=$SP2_CLOUD_ALERT_EMAIL" "CreditBalanceUsd=$SP2_CLOUD_CREDIT_BALANCE_USD"
fi
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" --query 'Stacks[0].Outputs' --output table
