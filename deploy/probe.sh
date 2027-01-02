#!/bin/sh
# deploy.probe_cmd: <url> <svc>. The service's answer; SIM's only once its emulated machine answers too (a hub serves its pages without one).
curl -sf -m 3 "$1" | jq -c --arg svc "$2" 'select($svc != "sim" or .power.state != null)'
