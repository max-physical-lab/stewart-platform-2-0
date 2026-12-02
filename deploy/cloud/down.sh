#!/bin/sh
# sh deploy/cloud/down.sh [--delete]: park the cloud tier at 0 vCPUs (Batch terminates its instances once their jobs end).
# --delete also deletes the stack. The bucket is Retain (its objects expire in 14 days; delete it by hand if wanted).
set -eu
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
REGION=ap-northeast-1
CE=$(aws cloudformation describe-stack-resource --region "$REGION" --stack-name "$STACK" --logical-resource-id ComputeEnvironment \
    --query StackResourceDetail.PhysicalResourceId --output text)
aws batch update-compute-environment --region "$REGION" --compute-environment "$CE" \
    --compute-resources minvCpus=0,desiredvCpus=0,maxvCpus=0 >/dev/null
echo "parked: $CE maxvCpus 0 (up.sh restores it)"
if [ "${1:-}" = "--delete" ]; then
    aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK"
    aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK"
    echo "deleted: $STACK"
fi
