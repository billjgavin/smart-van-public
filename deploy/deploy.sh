#!/usr/bin/env bash
# One-step remote deploy: bring the Orin to origin/main, restart van-web, and
# print the deployed HEAD — all over Tailscale, no physical van access.
#
# Retires the old git-bundle-over-scp dance (see deploy/README.md "Syncing the
# Orin"): with the shared GitHub remote the Orin is a plain `git pull` target.
# Thin by design (mirrors kiosk.sh): no business logic, just connect → pull →
# restart → report. Restarting van-web does NOT drop the Cloudflare tunnel
# (ADR-037), so a remote deploy is safe.
#
# Connect recipe is the off-LAN one from the runbook: tailnet IP + forced
# password auth (publickey-first hangs there). See deploy/README.md step 1.
#
# Usage:
#   deploy/deploy.sh              # deploy for real
#   deploy/deploy.sh --dry-run    # print the commands that would run, change nothing
#
# Config via env (no secrets hardcoded):
#   ORIN_HOST     Orin tailnet IP            (default 100.x.x.x)
#   ORIN_USER     login user on the Orin     (default bill)
#   ORIN_REPO     repo path on the Orin      (default ~/smart-van)
#   ORIN_BRANCH   branch to deploy           (default main)
#   ORIN_SERVICE  systemd unit to restart    (default van-web)
#   ORIN_SUDO_PW  sudo password for the restart, piped over the encrypted ssh
#                 channel. Leave unset if the Orin has a NOPASSWD sudoers line
#                 for `systemctl restart <service>`.
set -euo pipefail

ORIN_HOST="${ORIN_HOST:-100.x.x.x}"
ORIN_USER="${ORIN_USER:-bill}"
ORIN_REPO="${ORIN_REPO:-\$HOME/smart-van}"   # expanded on the Orin, not the laptop
ORIN_BRANCH="${ORIN_BRANCH:-main}"
ORIN_SERVICE="${ORIN_SERVICE:-van-web}"

# Force password auth — letting ssh try publickey/agent first hangs off-LAN.
SSH_OPTS=(-o PreferredAuthentications=password -o PubkeyAuthentication=no -o ConnectTimeout=10)

# van-web is a system unit (deploy/README.md "Install once"), so the restart
# needs sudo. If ORIN_SUDO_PW is set we pipe it with `sudo -S`; otherwise we
# assume the Orin has a NOPASSWD sudoers line for `systemctl restart`.
if [ -n "${ORIN_SUDO_PW:-}" ]; then
  restart_cmd='printf "%s\n" "$ORIN_SUDO_PW" | sudo -S systemctl restart '"${ORIN_SERVICE}"
else
  restart_cmd="sudo -n systemctl restart ${ORIN_SERVICE}"
fi

# The remote script: fast-forward only (never force), restart, then emit the
# deployed HEAD on its own line prefixed so the caller can grep it out.
remote_script=$(cat <<REMOTE
set -euo pipefail
cd "${ORIN_REPO}"
git pull --ff-only origin "${ORIN_BRANCH}"
${restart_cmd}
echo "DEPLOYED_HEAD=\$(git rev-parse HEAD)"
REMOTE
)

if [ "${1:-}" = "--dry-run" ]; then
  echo "# would ssh ${SSH_OPTS[*]} ${ORIN_USER}@${ORIN_HOST} and run:"
  echo "${remote_script}"
  exit 0
fi

# Run it. The sudo password (if any) is forwarded as a remote env var over the
# encrypted channel, never written into the script body. Any failure
# (unreachable Orin, non-fast-forward pull, restart error) exits non-zero here
# via set -e + ssh's propagated status — loud and non-destructive, no partial
# deploy.
output=$(ssh "${SSH_OPTS[@]}" "${ORIN_USER}@${ORIN_HOST}" \
  "ORIN_SUDO_PW='${ORIN_SUDO_PW:-}' bash -s" <<<"${remote_script}")

echo "${output}"
head=$(printf '%s\n' "${output}" | sed -n 's/^DEPLOYED_HEAD=//p')
if [ -z "${head}" ]; then
  echo "error: deploy ran but no HEAD reported — check the Orin output above" >&2
  exit 1
fi
echo "deployed ${ORIN_SERVICE} on ${ORIN_HOST} at ${head}"
