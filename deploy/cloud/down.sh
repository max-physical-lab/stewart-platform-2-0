#!/bin/sh
# sh deploy/cloud/down.sh [--delete]: park the cloud tier at 0 vCPUs: up.sh with MaxvCpus=0 (Batch terminates its instances once their
# jobs end). Unpark with up.sh. --delete deletes the stack instead. The bucket is Retain (its objects expire in 14 days).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
REGION=ap-northeast-1
if [ "${1:-}" = "--delete" ]; then
    aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK"
    aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK"
    echo "deleted: $STACK"
else
    SP2_CLOUD_MAX_VCPUS=0 sh "$HERE/up.sh" >/dev/null
    echo "parked: $STACK MaxvCpus=0 (deploy/cloud/up.sh unparks it)"
fi
