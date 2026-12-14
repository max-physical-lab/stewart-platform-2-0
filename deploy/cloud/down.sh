#!/bin/sh
# sh deploy/cloud/down.sh [--delete]: park the cloud tier of the region in ./region at 0 vCPUs: up.sh with MaxvCpus=0 (Batch terminates its
# instances once their jobs end). Unpark with up.sh. --delete deletes the stack instead (never the home region's: the other regions use its
# roles and the account's spend guard is in it). The bucket is Retain (its objects expire in 14 days).
set -eu
cd "$(dirname "$0")"
STACK=${SP2_CLOUD_STACK:-max-physical-lab-cloud}
. ./region.sh
if [ "${1:-}" = "--delete" ]; then
    [ "$REGION" != "$HOME_REGION" ] || { echo "down.sh: $REGION holds the account's roles and spend guard; not deleted" >&2; exit 64; }
    aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK"
    aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK"
    echo "deleted: $STACK ($REGION)"
else
    SP2_CLOUD_MAX_VCPUS=0 sh ./up.sh >/dev/null
    echo "parked: $STACK ($REGION) MaxvCpus=0 (deploy/cloud/up.sh unparks it)"
fi
