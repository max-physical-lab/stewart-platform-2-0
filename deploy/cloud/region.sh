# Sourced by up.sh and down.sh (with cwd = deploy/cloud). REGION: where the cloud tier runs, the one line of ./region (tools/cloud_aws.py
# reads the same file); SP2_CLOUD_REGION overrides it for one command. HOME_REGION: the stack that owns what the account has once (the IAM
# roles and the spend guard); batch.yaml's `Home` condition names the same region.
REGION=${SP2_CLOUD_REGION:-$(cat region)}
HOME_REGION=ap-northeast-1
