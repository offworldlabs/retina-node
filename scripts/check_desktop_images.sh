#!/usr/bin/env bash
# Check that every image of the desktop stack is public and multi-arch
set -euo pipefail

usage() {
  cat <<EOF
Usage: $0 <release compose> <desktop compose> <env file>

Check every image a desktop node runs: the release compose file plus the
desktop override, spectrum profile included. An image passes when it can be
read without logging in and is an image index with both linux/amd64 and
linux/arm64. Prints one line per image and exits 1 if any image fails.

Arguments:
  release compose   retina-node-<version>-docker-compose.yaml
  desktop compose   retina-node-<version>-docker-compose.desktop.yaml
  env file          desktop.env.example, for the variables the files need

Prerequisites: docker CLI with the compose plugin (no daemon needed), jq

Examples:
  $0 artifacts/retina-node-v1.0.0-docker-compose.yaml \\
     artifacts/retina-node-v1.0.0-docker-compose.desktop.yaml desktop.env.example
EOF
  exit 1
}

[ $# -eq 3 ] || usage
RELEASE_COMPOSE=$1
DESKTOP_COMPOSE=$2
ENV_FILE=$3

command -v docker &>/dev/null || { echo "Error: docker not found." >&2; exit 1; }
command -v jq &>/dev/null     || { echo "Error: jq not found." >&2; exit 1; }

# Compose keeps the normal docker config: Docker Desktop installs the compose
# plugin under ~/.docker/cli-plugins.
if ! listed=$(docker compose --env-file "${ENV_FILE}" --profile spectrum \
    -f "${RELEASE_COMPOSE}" -f "${DESKTOP_COMPOSE}" config --images); then
  echo "Error: docker compose could not read the compose files." >&2
  exit 1
fi
images=$(printf '%s\n' "${listed}" | sort -u)
if [ -z "${images}" ]; then
  echo "Error: the compose files name no images." >&2
  exit 1
fi

# Registry reads use a config without logins, so a private image fails here
# as it does on a fresh desktop. An empty config dir is not enough: with no
# "auths" at all, the CLI asks the platform credential helper (osxkeychain,
# pass or secretservice) for a stored login. DOCKER_AUTH_CONFIG adds logins
# too, so it is cleared.
work=$(mktemp -d)
trap 'rm -rf "${work}"' EXIT
mkdir "${work}/config"
echo '{"auths": {"anonymous.invalid": {}}}' > "${work}/config/config.json"

# `manifest inspect --verbose` prints an index as an array with one entry per
# platform, attestations as unknown/unknown, and a single image as one object.
# shellcheck disable=SC2016
summarise='(type == "array") as $index
  | [if $index then .[] else . end | .Descriptor.platform | "\(.os)/\(.architecture)"]
  | unique - ["unknown/unknown"]
  | if $index and ((["linux/amd64", "linux/arm64"] - .) == []) then "ok"
    elif $index then "index with \(join(", "))"
    else "single image, \(join(", "))" end'

failed=0
total=0
while IFS= read -r image; do
  total=$((total + 1))
  if ! manifest=$(DOCKER_CONFIG="${work}/config" DOCKER_AUTH_CONFIG='' \
      docker manifest inspect --verbose "${image}" 2>"${work}/stderr"); then
    result="not readable anonymously: $(tail -n 1 "${work}/stderr")"
  elif ! result=$(jq -r "${summarise}" <<<"${manifest}"); then
    result="unexpected output from docker manifest inspect"
  fi
  echo "${image}: ${result}"
  [ "${result}" = ok ] || failed=$((failed + 1))
done <<<"${images}"

if [ "${failed}" -gt 0 ]; then
  echo "Error: ${failed} of ${total} images are not public images for linux/amd64 and linux/arm64." >&2
  exit 1
fi
