#!/usr/bin/env bash
# Smoke-test a built image: it starts hardened (read-only, no capabilities), runs as a non-root user,
# reports healthy, serves OAuth metadata for MCP_PUBLIC_URL, and exits 2 on bad configuration.
#   docker build -t recipesage-mcp:dev . && ./scripts_docker_smoke.sh recipesage-mcp:dev
set -euo pipefail
image=${1:?usage: $0 <image>}
name=recipesage-mcp-smoke-$$
public=https://recipes-mcp.example.com
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$name" --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  -e RECIPESAGE_API_URL=https://recipes.example.com/api -e MCP_PUBLIC_URL="$public" \
  -e TOKEN_ENCRYPTION_KEY="$(head -c 32 /dev/urandom | base64)" "$image" >/dev/null

status=starting
for _ in $(seq 60); do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$name")
  [ "$status" = starting ] || break
  sleep 1
done
if [ "$status" != healthy ]; then
  docker logs "$name"
  echo "FAIL: container is $status" >&2
  exit 1
fi

uid=$(docker exec "$name" id -u)
[ "$uid" != 0 ] || { echo "FAIL: runs as root" >&2; exit 1; }

metadata=$(docker exec "$name" python -c "
import urllib.request
req = urllib.request.Request('http://127.0.0.1:8000/.well-known/oauth-protected-resource/mcp', headers={'Host': 'recipes-mcp.example.com'})
print(urllib.request.urlopen(req, timeout=5).read().decode())")
case "$metadata" in
  *"\"resource\":\"$public/mcp\""*) ;;
  *) echo "FAIL: unexpected metadata: $metadata" >&2; exit 1 ;;
esac

set +e
docker run --rm -e RECIPESAGE_API_URL=https://recipes.example.com/api -e TOKEN_ENCRYPTION_KEY=short "$image" >/dev/null 2>&1
code=$?
set -e
[ "$code" = 2 ] || { echo "FAIL: bad configuration exited $code, expected 2" >&2; exit 1; }

echo "OK: healthy, uid $uid, OAuth metadata served, bad config rejected"
