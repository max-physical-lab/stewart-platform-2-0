#!/bin/bash
# bash tools/cloud-infra.sh: the account-side pieces of the cloud data path, idempotent (re-run any time; every
# step says what it did). Names are in tools/cloud.env. Creates, in ap-northeast-1:
#   s3://$CLOUD_BUCKET        artifacts: objects/<sha256> (zstd), manifests/<asset hash>.json, jobs/<id>/…
#                             public access blocked; incomplete multipart uploads aborted after 1 day; jobs/ expire in 14 days
#   iam role + profile $CLOUD_PROFILE  what the box runs as: read/write on that bucket only (+ the deploy key parameter, P3)
# No secrets here: the box gets its credentials from the instance profile (tools/cloud-lib.sh attaches it at launch).
set -eu
. "$(dirname "$0")/cloud.env"
export AWS_PAGER="" AWS_DEFAULT_REGION=$CLOUD_REGION
b=$CLOUD_BUCKET r=$CLOUD_PROFILE
acct=$(aws sts get-caller-identity --query Account --output text)

if aws s3api head-bucket --bucket "$b" 2>/dev/null; then echo "bucket $b: exists"
else
  aws s3api create-bucket --bucket "$b" --create-bucket-configuration LocationConstraint="$CLOUD_REGION" >/dev/null && echo "bucket $b: created"
fi
aws s3api put-public-access-block --bucket "$b" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-lifecycle-configuration --bucket "$b" --lifecycle-configuration '{"Rules":[
 {"ID":"abort-incomplete-multipart","Status":"Enabled","Filter":{"Prefix":""},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":1}},
 {"ID":"jobs-expire","Status":"Enabled","Filter":{"Prefix":"jobs/"},"Expiration":{"Days":14}},
 {"ID":"patches-expire","Status":"Enabled","Filter":{"Prefix":"patches/"},"Expiration":{"Days":14}}]}' >/dev/null
echo "bucket $b: public access blocked, lifecycle set (multipart abort 1 d, jobs/ 14 d)"

trust='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
if aws iam get-role --role-name "$r" >/dev/null 2>&1; then echo "role $r: exists"
else aws iam create-role --role-name "$r" --assume-role-policy-document "$trust" --description "sp2 warm box: its artifact bucket only" >/dev/null && echo "role $r: created"; fi
pol=$(cat <<JSON
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:AbortMultipartUpload","s3:ListMultipartUploadParts"],"Resource":"arn:aws:s3:::$b/*"},
 {"Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation"],"Resource":"arn:aws:s3:::$b"},
 {"Effect":"Allow","Action":["ssm:GetParameter"],"Resource":"arn:aws:ssm:$CLOUD_REGION:$acct:parameter/sp2/*"}]}
JSON
)
aws iam put-role-policy --role-name "$r" --policy-name sp2-artifacts --policy-document "$pol"
if aws iam get-instance-profile --instance-profile-name "$r" >/dev/null 2>&1; then echo "profile $r: exists"
else aws iam create-instance-profile --instance-profile-name "$r" >/dev/null && echo "profile $r: created"; fi
aws iam get-instance-profile --instance-profile-name "$r" --query 'InstanceProfile.Roles[].RoleName' --output text | grep -qx "$r" \
  || { aws iam add-role-to-instance-profile --instance-profile-name "$r" --role-name "$r" && echo "profile $r: role added"; }
echo "role $r: policy sp2-artifacts set (bucket $b, ssm /sp2/*)"
