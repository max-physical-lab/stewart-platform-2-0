# Sourced by deploy/*.sh (not run): the names the scripts accept, read from deploy/endpoints.json, the one table.
#   sp2_services <endpoints.json>  services with a launchd label, joined by |  (sim|real|camd: deploy-felix.sh, sp2-host.sh)
#   sp2_jobs <endpoints.json>      launchd jobs that are not network services, joined by |  (backup|lanewatch: install.sh)
#   sp2_probe <endpoints.json> <svc>  the path that answers the service's sha (its `probe`, default /api/deploy)
# sp2_has <|-joined list> <name>: is <name> one of them (a name holding a | never is).
# jq exits non-zero on a missing file or tool, so the caller does `x=$(sp2_services "$ep") || exit 78`.
sp2_services() { jq -r '[.services | to_entries[] | select(.value.label) | .key] | join("|")' "$1"; }
sp2_jobs() { jq -r '[.jobs | to_entries[] | .key] | join("|")' "$1"; }
sp2_probe() { jq -r --arg s "$2" '.services[$s].probe // "/api/deploy"' "$1"; }
sp2_has() { case $2 in '' | *'|'*) return 1 ;; esac; case "|$1|" in *"|$2|"*) return 0 ;; esac; return 1; }
