#!/usr/bin/env bash
# build the plugin with plain javac against the jars your Paper server already has.
# no gradle/maven: the classpath is the server's libraries/ (paper-api, adventure, gson...) + Vault.jar
#
#   ./build.sh            -> build/BlackMarket.jar
#   ./build.sh --deploy   -> also copies the jar + catalog.json into $SERVER/plugins
#
# env: SERVER (default ~/zion/mc-server), JAVAC (default: javac on PATH, else $JAVA_HOME/bin/javac)
set -euo pipefail
cd "$(dirname "$0")"

SERVER="${SERVER:-$HOME/zion/mc-server}"
if [[ -z "${JAVAC:-}" ]]; then
  if command -v javac >/dev/null; then JAVAC=javac
  elif [[ -n "${JAVA_HOME:-}" && -x "$JAVA_HOME/bin/javac" ]]; then JAVAC="$JAVA_HOME/bin/javac"
  else echo "no javac. on void: sudo xbps-install -S openjdk25  (the -jre package doesn't have it)" >&2; exit 1
  fi
fi

[[ -d "$SERVER/libraries" ]] || { echo "no $SERVER/libraries, set SERVER=/path/to/paper/server (start it once first)" >&2; exit 1; }
VAULT="$(find "$SERVER/plugins" -maxdepth 1 -iname 'vault*.jar' | head -n1)"
[[ -n "$VAULT" ]] || { echo "no Vault jar in $SERVER/plugins" >&2; exit 1; }
CP="$(find "$SERVER/libraries" -name '*.jar' | tr '\n' ':')$VAULT"

rm -rf build
mkdir -p build/classes
"$JAVAC" --release 21 -Xlint:all,-processing,-serial,-classfile -d build/classes -cp "$CP" \
  $(find src/main/java -name '*.java')
cp -r src/main/resources/. build/classes/

# a jar is a zip; python's zipfile saves needing the JDK's jar tool
( cd build/classes && python3 -m zipfile -c ../BlackMarket.jar ./* )
echo "built $(pwd)/build/BlackMarket.jar"

if [[ "${1:-}" == "--deploy" ]]; then
  [[ -f catalog.json ]] || { echo "no plugin/catalog.json, run tools/build_catalog.py first" >&2; exit 1; }
  mkdir -p "$SERVER/plugins/BlackMarket"
  cp build/BlackMarket.jar "$SERVER/plugins/BlackMarket.jar"
  cp catalog.json "$SERVER/plugins/BlackMarket/catalog.json"
  echo "deployed to $SERVER/plugins (restart, or /bm reload if only the catalog changed)"
fi
