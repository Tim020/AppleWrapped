#!/usr/bin/env bash
# DEVELOPMENT ONLY. Starts a throwaway Couchbase Community 8.0 node on localhost
# and initialises it. Never run this against a real cluster.
#
#   AW_DEV_PASSWORD=... ./dev_couchbase.sh start <container-name>
#   ./dev_couchbase.sh stop <container-name>
set -euo pipefail

action="${1:?start or stop}"
name="${2:?container name}"

if [[ "$action" == "stop" ]]; then
    docker rm -f -v "$name"
    exit 0
fi

: "${AW_DEV_PASSWORD:?set AW_DEV_PASSWORD to a throwaway password}"

ports=()
for p in 8091-8097 9123 11207 11210 11280 18091-18097; do
    ports+=(-p "127.0.0.1:$p:$p")
done
docker run -d --name "$name" "${ports[@]}" couchbase/server:community-8.0.0 >/dev/null

until curl -sf -o /dev/null http://127.0.0.1:8091/ui/index.html; do sleep 2; done

docker exec "$name" couchbase-cli cluster-init \
    --cluster 127.0.0.1 \
    --cluster-username Administrator \
    --cluster-password "$AW_DEV_PASSWORD" \
    --services data,index,query \
    --cluster-ramsize 1024 \
    --cluster-index-ramsize 512 \
    --index-storage-setting default
