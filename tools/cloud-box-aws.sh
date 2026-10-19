#!/bin/sh
# Piped over ssh (`ssh box sh -s`) by tools/cloud-ship.sh to a box without the aws CLI: AWS CLI v2 for arm64 from the
# official zip (the box reads and writes the artifact bucket with its instance profile: no keys on it). Idempotent.
set -eu
command -v aws >/dev/null 2>&1 && exit 0
SUDO=${SUDO-sudo}
d=$(mktemp -d)
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends unzip >/dev/null
curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip -o "$d/aws.zip"
unzip -q "$d/aws.zip" -d "$d"
$SUDO "$d/aws/install" --update >/dev/null
rm -rf "$d"
aws --version
