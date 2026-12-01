#!/usr/bin/env bash
# Runs the real installer against Docker and the shared Caddy (studio-edge).
#
#   sudo install/server-test.sh --image IMAGE --i-understand [--edge-script FILE]
#
# It takes over ports 80 and 443, the studioapps network, the ledger and ledgerstudio compose
# projects and /usr/local/bin/{ledger,ledgerstudio,studioapps}, so run it only on a throwaway VM,
# never on a server
# in use. IMAGE is a Ledger image to install (for example ghcr.io/studioappsorg/ledger:0.9.16,
# or one built from this repo with: docker build -f server/Dockerfile -t ledger-test .).
# The caddy:2 and caddy:2.10 images must be available.
#
# Sites are served with Caddy's own certificate authority ("tls internal"), so nothing here
# needs a real domain or Let's Encrypt.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
INSTALLER="$HERE/install.sh"
IMAGE=""; EDGE_SCRIPT=""; SURE=0
while [ $# -gt 0 ]; do
  case $1 in
    --image) IMAGE=$2; shift 2 ;;
    --edge-script) EDGE_SCRIPT=$2; shift 2 ;;
    --i-understand) SURE=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$IMAGE" ] || { echo "Give the Ledger image to install: --image IMAGE" >&2; exit 2; }
[ "$SURE" = 1 ] || { echo "This takes over Docker, ports 80/443 and /usr/local/bin. Add --i-understand on a throwaway VM." >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run it as root (sudo)." >&2; exit 2; }

WORK=$(mktemp -d)
export STUDIOAPPS_EDGE_DIR="$WORK/edge"
export LEDGER_SKIP_INTERNET_CHECK=1 LEDGER_HTTPS_WAIT=2
DIR="$WORK/ledger"
PASSED=0

ok() { PASSED=$((PASSED + 1)); printf '  \033[32mok\033[0m %s\n' "$*"; }
bad() { printf '  \033[31mFAILED\033[0m %s\n' "$*" >&2; exit 1; }

reset_server() {
  docker rm -f studioapps-edge t-other t-squatter >/dev/null 2>&1 || true
  local project
  for project in ledger ledgerstudio; do
    docker ps -aq --filter "label=com.docker.compose.project=$project" | xargs -r docker rm -f >/dev/null 2>&1 || true
  done
  docker network rm studioapps ledger_default ledgerstudio_default t-clash >/dev/null 2>&1 || true
  docker volume rm ledgerstudio_caddy_data ledgerstudio_caddy_config >/dev/null 2>&1 || true
  rm -rf "${WORK:?}/edge" "${WORK:?}/ledger"
  rm -f /usr/local/bin/ledger /usr/local/bin/ledgerstudio /usr/local/bin/studioapps \
    /etc/cron.daily/ledger-backup /etc/cron.daily/ledgerstudio-backup
}
trap 'reset_server; rm -rf "${WORK:?}"' EXIT

edge_args=()
[ -n "$EDGE_SCRIPT" ] && edge_args=(--edge-script "$EDGE_SCRIPT")
install_new() { # the installer being tested
  bash "$INSTALLER" --domain books.test --yes --skip-dns-check --dir "$DIR" --image "$IMAGE" \
    --caddy-extra "tls internal" "${edge_args[@]}"
}
install_renamed() { # the last LedgerStudio installer (0.9.18), from before the rename to Ledger
  local old="$WORK/install-0.9.18.sh"
  git -C "$HERE/.." show 54c6fed:install/install.sh >"$old"
  LEDGERSTUDIO_SKIP_INTERNET_CHECK=1 LEDGERSTUDIO_HTTPS_WAIT=2 bash "$old" --domain books.test --yes \
    --skip-dns-check --dir "$DIR" --image "$IMAGE" --caddy-extra "tls internal" "${edge_args[@]}" >/dev/null
}
install_old() { # the 0.9.15 installer, which runs Ledger's own Caddy
  local old="$WORK/install-0.9.15.sh"
  git -C "$HERE/.." show v0.9.13:install/install.sh >"$old" 2>/dev/null \
    || git -C "$HERE/.." show 51ae6c3:install/install.sh >"$old"
  # It can't skip its internet check or its long wait for a public certificate; this test has neither.
  # shellcheck disable=SC2016  # the $(...) is text to find in the old installer
  # (And on a machine without ss, its port check failed outright.)
  sed -i 's/^  check_internet$/  : check_internet/; s/for i in \$(seq 1 60)/for i in $(seq 1 1)/;
          s/command -v ss >\/dev\/null 2>&1 || return$/command -v ss >\/dev\/null 2>\&1 || return 0/' "$old"
  bash "$old" --domain books.test --yes --skip-dns-check --dir "$DIR" --image "$IMAGE" >/dev/null
  # Serve it with Caddy's own authority, as the new installer's --caddy-extra does.
  sed -i 's/^\treverse_proxy app:8080$/\ttls internal\n\treverse_proxy app:8080/' "$DIR/Caddyfile"
  (cd "$DIR" && docker compose restart caddy >/dev/null)
}
# What https://HOST answers on this machine (127.0.0.1), and the certificate it shows.
answer() { curl -sk --noproxy '*' --max-time 5 --resolve "$1:443:127.0.0.1" "https://$1${2:-/api/v1/health}"; }
wait_answer() {
  local _
  for _ in $(seq 1 30); do answer "$1" | grep -q "${2:-\"status\":\"ok\"}" && return 0; sleep 1; done
  return 1
}
fingerprint() {
  echo | openssl s_client -connect 127.0.0.1:443 -servername "$1" 2>/dev/null | openssl x509 -noout -fingerprint -sha256
}
other_app() { # another Studio app on the shared Caddy, at other.test
  docker rm -f t-other >/dev/null 2>&1 || true
  docker run -d --name t-other --network studioapps --network-alias other-app caddy:2.10 \
    caddy respond --listen :8080 "the other app" >/dev/null
  printf 'other.test {\n\timport studio other\n\ttls internal\n\treverse_proxy other-app:8080\n}\n' >"$WORK/other.caddy"
  studioapps site add other --file "$WORK/other.caddy" >/dev/null
}

reset_server
mkdir -p "$WORK"

echo "A fresh install"
install_new >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "the installer failed"; }
wait_answer books.test || bad "https://books.test didn't answer"
ok "answers at https://books.test through the shared Caddy"
grep -q '^  caddy:' "$DIR/compose.yml" && bad "compose.yml still has its own Caddy"
docker ps --format '{{.Names}} {{.Ports}}' | grep -v studioapps-edge | grep -q ':443->' && bad "something other than the shared Caddy holds 443"
ok "no Caddy of its own; only the shared Caddy holds ports 80 and 443"
studioapps sites | grep -q 'ledger .*books.test .*ledger-app:8080' || bad "studioapps sites doesn't list it"
ok "studioapps sites lists it"
[ "$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' ledger-app-1 | sed -n 's/^LEDGER_TRUSTED_PROXIES=//p')" = "172.31.250.2" ] \
  || bad "the app doesn't trust only the shared Caddy"
ok "trusts forwarded addresses from 172.31.250.2 only"
docker run --rm --network studioapps caddy:2.10 caddy version >/dev/null
from_inside=$(docker run --rm --network studioapps --entrypoint "" "$IMAGE" python -c \
  "import urllib.request as u; print(u.urlopen(u.Request('http://ledger-app:8080/api/v1/health', headers={'X-Forwarded-For': '1.2.3.4'})).status)")
[ "$from_inside" = 200 ] || bad "the app isn't reachable on the studioapps network"
ok "reachable by the shared Caddy as ledger-app:8080"

echo "Running it again"
db_before=$(stat -c %i "$DIR/data/ledgerstudio.db")
install_new >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "the second run failed"; }
wait_answer books.test || bad "it stopped answering after a second run"
[ "$(stat -c %i "$DIR/data/ledgerstudio.db")" = "$db_before" ] || bad "the second run replaced the data"
ok "a second run keeps the data and keeps answering"

echo "Sharing the server"
other_app
wait_answer other.test "the other app" || bad "the other app doesn't answer"
wait_answer books.test || bad "Ledger stopped answering when another app joined"
ok "another app and Ledger both answer, at their own addresses"
install_new >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "re-running beside another app failed"; }
wait_answer other.test "the other app" || bad "re-running Ledger's installer broke the other app"
ok "re-running Ledger's installer leaves the other app alone"

echo "Uninstalling"
echo uninstall | ledger uninstall >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "uninstall failed"; }
studioapps sites | grep -q '^ledger ' && bad "the site is still on the shared Caddy"
[ -f "$DIR/data/ledgerstudio.db" ] || bad "uninstall deleted the books"
wait_answer other.test "the other app" || bad "uninstalling Ledger broke the other app"
ok "takes the site off, keeps the books, and the other app carries on"

echo "Upgrading an install from before the rename (LedgerStudio 0.9.18)"
reset_server
mkdir -p "$WORK"
install_renamed
wait_answer books.test || bad "the LedgerStudio install didn't answer"
db_before=$(stat -c %i "$DIR/data/ledgerstudio.db")
install_new >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "upgrading it failed"; }
wait_answer books.test || bad "it doesn't answer after upgrading"
[ "$(stat -c %i "$DIR/data/ledgerstudio.db")" = "$db_before" ] || bad "upgrading replaced the data"
[ "$(docker ps -q --filter label=com.docker.compose.project=ledgerstudio --filter label=com.docker.compose.service=app | wc -l)" = 1 ] \
  && [ -z "$(docker ps -q --filter label=com.docker.compose.project=ledger)" ] || bad "the app isn't running exactly once, in its old project"
studioapps sites | grep -q 'ledgerstudio .*books.test .*ledgerstudio-app:8080' || bad "its site changed name or address"
[ "$(readlink /usr/local/bin/ledgerstudio)" = /usr/local/bin/ledger ] && [ ! -e /etc/cron.daily/ledgerstudio-backup ] \
  || bad "the old command isn't a link to the new one, or there are two nightly jobs"
ledger version >/dev/null || bad "the ledger command doesn't work"
ok "keeps its data, project, site and address; ledger and ledgerstudio both work"

echo "Moving an install from 0.9.15 (its own Caddy)"
reset_server
mkdir -p "$WORK"
install_old
wait_answer books.test || bad "the 0.9.15-style install didn't answer"
cert_before=$(fingerprint books.test)
echo "marker" >"$DIR/data/marker"
install_new >"$WORK/out.log" 2>&1 || { tail -20 "$WORK/out.log"; bad "moving it failed"; }
wait_answer books.test || bad "it doesn't answer after moving"
ok "answers through the shared Caddy after moving"
[ "$(fingerprint books.test)" = "$cert_before" ] || bad "the certificate changed (it wasn't carried over)"
ok "with the same certificate"
[ -f "$DIR/data/marker" ] && [ -f "$DIR/data/ledgerstudio.db" ] || bad "the data didn't survive"
ls -d "$DIR"/backups/before-shared-caddy-*/ >/dev/null 2>&1 || bad "the old setup wasn't kept"
[ ! -f "$DIR/Caddyfile" ] || bad "the old Caddyfile is still in place"
docker volume inspect ledgerstudio_caddy_data >/dev/null 2>&1 || bad "the old Caddy's storage was removed"
ok "data kept, old setup kept in backups/, old Caddy's storage left for the owner to remove"

echo "A move that fails is put back"
reset_server
mkdir -p "$WORK"
install_old
wait_answer books.test || bad "the 0.9.15-style install didn't answer"
docker network create --subnet 172.31.250.128/25 t-clash >/dev/null  # the shared Caddy can't start
if install_new >"$WORK/out.log" 2>&1; then bad "the installer should have stopped"; fi
grep -q "back on its own Caddy" "$WORK/out.log" || { tail -20 "$WORK/out.log"; bad "it didn't say the old setup is back"; }
grep -q '^  caddy:' "$DIR/compose.yml" || bad "the old compose.yml wasn't put back"
wait_answer books.test || bad "the old setup doesn't answer again"
ok "the old setup is back and answering"
docker network rm t-clash >/dev/null

echo "Something else on port 443"
reset_server
mkdir -p "$WORK"
docker run -d --name t-squatter -p 443:443 caddy:2.10 caddy respond --listen :443 squatter >/dev/null
if install_new >"$WORK/out.log" 2>&1; then bad "the installer should have stopped"; fi
grep -q "t-squatter is using ports 80 and 443" "$WORK/out.log" || { tail -20 "$WORK/out.log"; bad "it didn't name what holds the port"; }
[ ! -f "$DIR/compose.yml" ] || bad "it went ahead and wrote the setup"
ok "stops, names the container holding the port, and changes nothing"

printf '\n\033[32m%s checks passed\033[0m\n' "$PASSED"
