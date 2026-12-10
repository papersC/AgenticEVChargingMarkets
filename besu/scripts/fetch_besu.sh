#!/usr/bin/env bash
# Downloads Hyperledger Besu (and a Java 25 runtime if the local Java is older) into tools/.
set -euo pipefail
V="${1:-26.11.3}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$ROOT/tools" && cd "$ROOT/tools"
if [ ! -d "besu-$V" ]; then
  curl -sL -o "besu-$V.tar.gz" "https://github.com/besu-eth/besu/releases/download/$V/besu-$V.tar.gz"
  curl -sL -o "besu-$V.tar.gz.sha256" "https://github.com/besu-eth/besu/releases/download/$V/besu-$V.tar.gz.sha256"
  sha256sum -c "besu-$V.tar.gz.sha256"
  tar xzf "besu-$V.tar.gz"
fi
JV=$(java -version 2>&1 | awk -F'"' '/version/ {print $2}' | cut -d. -f1 || echo 0)
if [ "${JV:-0}" -lt 25 ] && [ ! -d jre ]; then
  curl -sL -o jre.tar.gz "https://api.adoptium.net/v3/binary/latest/25/ga/linux/x64/jre/hotspot/normal/eclipse"
  mkdir -p jre && tar xzf jre.tar.gz -C jre --strip-components=1
fi
