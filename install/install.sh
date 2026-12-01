#!/usr/bin/env bash
# Ledger installer: https://github.com/studioappsorg/ledger_studio
#
#   curl -fsSL https://getstudioapps.com/ledger | sudo bash
#
# On a fresh Ubuntu or Debian server, this:
#   1. installs Docker (if it isn't there),
#   2. checks your domain points at this server,
#   3. sets up the server's shared Caddy (the `studioapps` command, from studio-edge),
#      which every Studio app on the server uses. It holds ports 80 and 443 and gets and
#      renews each app's HTTPS certificate, so other Studio apps can share the server,
#   4. runs Ledger behind it, and adds a `ledger` command for updates,
#      backups and logs, and a nightly backup and check of the books.
#
# Running it again is safe: it keeps your data and settings and updates the setup.
# An install from before 0.9.16, with its own Caddy, is moved onto the shared Caddy
# with its certificate; if that fails, the old setup is put back.
#
# Options (all optional; you're asked for anything missing):
#   --domain books.example.com   the address Ledger will live at
#   --email you@example.com     for certificate expiry notices from Let's Encrypt
#   --dir DIR                   where it's installed (default /opt/studioapps/ledger; an install
#                               from before the rename stays in /opt/studioapps/ledgerstudio,
#                               and one from before 0.9.16 in /opt/ledgerstudio)
#   --image IMAGE               the Ledger container image to run
#   --edge-script FILE          install the shared Caddy's script from this file, not GitHub
#   --caddy-extra TEXT          extra lines for Ledger's site in Caddy, e.g. "tls internal"
#   --yes                       don't ask questions (needs --domain)
#   --skip-dns-check            don't check the domain points here
#   --dry-run                   write the files, but don't install or start anything

# Plain `sh` (dash on Ubuntu) can't run this script. Say so before it trips over Bash syntax.
if [ -z "${BASH_VERSION:-}" ]; then
  echo "Ledger's installer needs bash. Run it like this:" >&2
  echo "  curl -fsSL https://getstudioapps.com/ledger | sudo bash" >&2
  exit 1
fi

set -Eeuo pipefail
# Never stop silently: say where it went wrong.
trap 'printf "\nError: the installer stopped unexpectedly (line %s). Please report this, with the output above.\n" "$LINENO" >&2' ERR

# Until 1.0 the newest release; from 1.0, the major version (`:1`), so a future 2.0
# with breaking changes never arrives through `ledger update` by surprise.
DEFAULT_IMAGE="ghcr.io/studioappsorg/ledger:latest"
DEFAULT_DIR="/opt/studioapps/ledger"
APP_UID=10001  # the container's ledger user

# Before the rename to Ledger (0.10) it was LedgerStudio: in /opt/studioapps/ledgerstudio (or
# /opt/ledgerstudio before 0.9.16), with a `ledgerstudio` command, LEDGERSTUDIO_* settings and
# this image. Such a server stays in its folder and keeps its Docker project, its site on the
# shared Caddy and its address there (ledgerstudio-app), so the running app is replaced in place
# and never runs twice on the same books. The rest moves over.
RENAMED_DIR="/opt/studioapps/ledgerstudio"
OLD_DIR="/opt/ledgerstudio"  # installs from before 0.9.16 stay here
LEGACY_IMAGE="ghcr.io/studioappsorg/ledgerstudio"

# The shared Caddy's script (studio-edge), pinned to the version this installer was tested
# with. To move to a newer one, run install/server-test.sh with it, then change both values.
EDGE_VERSION="0.1.0"
EDGE_SHA256="e52391e30d05f40ff1c0c42074e36c4658f9892d0be76277d058d7a6cb066bef"
EDGE_URL="https://github.com/studioappsorg/studio-edge/releases/download/v$EDGE_VERSION/edge-$EDGE_VERSION.sh"
# Fixed by studio-edge: the shared Caddy is always at 172.31.250.2 on the studioapps network.
EDGE_CONTAINER="studioapps-edge"
EDGE_DIR="${STUDIOAPPS_EDGE_DIR:-/opt/studioapps/edge}"
SITE_NAME="ledger"  # and PROJECT, APP_HOST: see parse_args

# Everything runs from main(), at the very end, so a half-downloaded script does nothing.

bold=""; dim=""; red=""; green=""; reset=""
if [ -t 1 ]; then
  bold=$'\e[1m'; dim=$'\e[2m'; red=$'\e[31m'; green=$'\e[32m'; reset=$'\e[0m'
fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n%s==> %s%s\n' "$bold" "$*" "$reset"; }
ok()   { printf '%s✓%s %s\n' "$green" "$reset" "$*"; }
warn() { printf '%s!%s %s\n' "$red" "$reset" "$*" >&2; }
die()  { printf '\n%sError:%s %s\n' "$red" "$reset" "$*" >&2; exit 1; }

# Questions read from the terminal, because stdin is this script when piped from curl.
has_tty() { [ -r /dev/tty ] && [ -w /dev/tty ] && { : < /dev/tty; } 2>/dev/null; }
ask() {
  local prompt=$1 default=${2:-} answer
  if [ -n "$default" ]; then prompt="$prompt [$default]"; fi
  printf '%s: ' "$prompt" > /dev/tty
  IFS= read -r answer < /dev/tty || answer=""
  printf '%s' "${answer:-$default}"
}

valid_domain() {
  [[ $1 =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ ]]
}

usage() { sed -n '2,30p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------------------

parse_args() {
  DOMAIN=""; ACME_EMAIL=""; DIR=""; IMAGE=""; YES=0; DRY_RUN=0; SKIP_DNS=0
  EDGE_SCRIPT=""; CADDY_EXTRA=""
  while [ $# -gt 0 ]; do
    case $1 in
      --domain) DOMAIN=${2:-}; shift 2 ;;
      --email) ACME_EMAIL=${2:-}; shift 2 ;;
      --dir) DIR=${2:-}; shift 2 ;;
      --image) IMAGE=${2:-}; shift 2 ;;
      --edge-script) EDGE_SCRIPT=${2:-}; shift 2 ;;
      --caddy-extra) CADDY_EXTRA=${2:-}; shift 2 ;;
      --yes|-y) YES=1; shift ;;
      --skip-dns-check) SKIP_DNS=1; shift ;;
      --dry-run) DRY_RUN=1; shift ;;
      --help|-h) usage; exit 0 ;;
      *) die "Unknown option: $1 (try --help)" ;;
    esac
  done
  DOMAIN=$(printf '%s' "$DOMAIN" | tr '[:upper:]' '[:lower:]' | sed 's|^https\{0,1\}://||; s|/.*$||')
  if [ -z "$DIR" ]; then
    DIR=$DEFAULT_DIR
    if [ ! -f "$DIR/.env" ]; then
      if [ -f "$RENAMED_DIR/.env" ]; then DIR=$RENAMED_DIR; elif [ -f "$OLD_DIR/.env" ]; then DIR=$OLD_DIR; fi
    fi
  fi
  DIR=${DIR%/}
  [ -n "$DIR" ] && [ "$DIR" != "/" ] || die "--dir needs a folder, e.g. --dir /opt/studioapps/ledger"
  # An install from before the rename (any setup this installer didn't write) keeps its Docker
  # project, site and address.
  PROJECT=ledger; APP_HOST=ledger-app
  if [ -f "$DIR/compose.yml" ] && ! grep -q '^name: ledger$' "$DIR/compose.yml"; then
    PROJECT=ledgerstudio; SITE_NAME=ledgerstudio; APP_HOST=ledgerstudio-app
  fi
  if [ -n "$EDGE_SCRIPT" ] && [ ! -f "$EDGE_SCRIPT" ]; then die "No such file: $EDGE_SCRIPT"; fi
}

load_existing() {
  # Re-running: keep what was chosen last time unless told otherwise.
  if [ -f "$DIR/.env" ]; then
    local key value
    while IFS='=' read -r key value; do
      case $key in
        LEDGER_DOMAIN|LEDGERSTUDIO_DOMAIN) [ -n "$DOMAIN" ] || DOMAIN=$value ;;
        ACME_EMAIL) [ -n "$ACME_EMAIL" ] || ACME_EMAIL=$value ;;
        LEDGER_IMAGE|LEDGERSTUDIO_IMAGE) [ -n "$IMAGE" ] || IMAGE=$value ;;
      esac
    done < "$DIR/.env"
    EXISTING=1
  else
    EXISTING=0
  fi
  # An install from before 0.9.16 runs its own Caddy, which has to make way for the shared one.
  OLD_STYLE=0
  if [ -f "$DIR/compose.yml" ] && grep -q '^  caddy:' "$DIR/compose.yml"; then OLD_STYLE=1; fi
  # The old image name moves to the new one when it follows the newest release. A pinned
  # version stays as it is: versions before the rename exist only under the old name.
  if [ "$IMAGE" = "$LEGACY_IMAGE:latest" ]; then IMAGE=$DEFAULT_IMAGE; fi
  [ -n "$IMAGE" ] || IMAGE=$DEFAULT_IMAGE
}

check_system() {
  step "Checking this server"
  [ "$(uname -s)" = "Linux" ] || die "Ledger installs on Linux servers."
  if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
    die "Run it as root: curl -fsSL https://getstudioapps.com/ledger | sudo bash"
  fi
  case $(uname -m) in
    x86_64|amd64|aarch64|arm64) ;;
    *) die "This processor ($(uname -m)) isn't supported. Use a 64-bit Intel/AMD or ARM server." ;;
  esac
  local memory_mb disk_mb
  memory_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
  if [ "$memory_mb" -gt 0 ] && [ "$memory_mb" -lt 900 ]; then
    warn "This server has ${memory_mb} MB of memory. 1 GB or more is recommended."
  fi
  local probe=$DIR  # the nearest folder that exists: on some servers even /opt doesn't yet
  while [ ! -d "$probe" ]; do probe=$(dirname "$probe"); done
  disk_mb=$(df -Pm "$probe" 2>/dev/null | awk 'NR==2 {print $4}' || true)
  if [ -n "$disk_mb" ] && [ "$disk_mb" -lt 2048 ]; then
    warn "Only ${disk_mb} MB of disk space is free. 2 GB or more is recommended."
  fi
  # shellcheck disable=SC1091
  ok "$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-Linux}"), $(uname -m), ${memory_mb} MB memory"
}

# Catch servers that can't reach the internet, or have no public IPv4 address, before
# anything else: otherwise they fail later with confusing download or certificate errors.
check_internet() {
  local problem=""
  if command -v ip >/dev/null 2>&1 && ! ip -4 route show default 2>/dev/null | grep -q .; then
    problem="This server has no public IPv4 address (it has no IPv4 route to the internet).
Ledger needs one: your domain's A record points to it, and it's how the server downloads
Docker and Ledger. In your hosting provider's dashboard, make sure the server has a public
IPv4 address (some providers offer IPv6-only or private-network-only servers). Then restart the
server and run the installer again."
  elif command -v curl >/dev/null 2>&1 && ! curl -4 -fsS --max-time 15 -o /dev/null https://get.docker.com 2>/dev/null; then
    problem="This server can't reach the internet: https://get.docker.com didn't answer.
Check its network and firewall settings in your hosting provider's dashboard (outgoing
connections must be allowed), then run the installer again."
  fi
  [ -z "$problem" ] && return
  # For install/server-test.sh, on a machine whose network allows only what the test needs.
  if [ "${LEDGER_SKIP_INTERNET_CHECK:-${LEDGERSTUDIO_SKIP_INTERNET_CHECK:-0}}" = 1 ]; then warn "(not checked) $problem"; return; fi
  if [ "$DRY_RUN" -eq 1 ]; then warn "(dry run) $problem"; return; fi
  die "$problem"
}

choose_domain() {
  step "Your Ledger address"
  if [ -z "$DOMAIN" ]; then
    if [ "$YES" -eq 1 ] || ! has_tty; then die "Give the address with --domain, e.g. --domain books.yourbusiness.com"; fi
    say "Ledger needs its own address, like ${bold}books.yourbusiness.com${reset}."
    say "In your domain's DNS settings, add an ${bold}A record${reset} for it pointing to this server's IP address."
    while :; do
      DOMAIN=$(ask "Address" | tr '[:upper:]' '[:lower:]' | sed 's|^https\{0,1\}://||; s|/.*$||')
      valid_domain "$DOMAIN" && break
      warn "That doesn't look like a domain name. Try something like books.yourbusiness.com"
    done
  fi
  valid_domain "$DOMAIN" || die "\"$DOMAIN\" isn't a valid domain name."
  if [ -z "$ACME_EMAIL" ] && [ "$YES" -eq 0 ] && has_tty; then
    ACME_EMAIL=$(ask "Your email, for certificate notices (optional)" "")
  fi
  ok "https://$DOMAIN"
}

install_docker() {
  step "Docker"
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    local version
    version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || version=""
    if [ -z "$version" ] && [ "$DRY_RUN" -eq 0 ]; then
      systemctl start docker >/dev/null 2>&1 || true
      version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || version=""
      [ -n "$version" ] || die "Docker is installed but isn't running. Try: systemctl start docker"
    fi
    ok "Docker ${version:+$version }is ready"
    return
  fi
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would install Docker from get.docker.com)${reset}"; return; fi
  command -v curl >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq curl; }
  say "Installing Docker (a minute or two)..."
  curl -fsSL https://get.docker.com | sh >/tmp/ledger-docker-install.log 2>&1 \
    || die "Installing Docker failed. Details: /tmp/ledger-docker-install.log"
  systemctl enable --now docker >/dev/null 2>&1 || true
  docker compose version >/dev/null 2>&1 || die "Docker installed, but 'docker compose' isn't available."
  ok "Docker installed"
}

public_ip() {
  curl -4 -fsS --max-time 10 https://api.ipify.org 2>/dev/null \
    || curl -4 -fsS --max-time 10 https://ifconfig.me 2>/dev/null \
    || true
}

resolved_ips() {
  getent ahostsv4 "$DOMAIN" 2>/dev/null | awk '{print $1}' | sort -u
}

check_dns() {
  step "Checking $DOMAIN points to this server"
  if [ "$SKIP_DNS" -eq 1 ] || [ "$DRY_RUN" -eq 1 ]; then say "${dim}(skipped)${reset}"; return; fi
  local ip found
  ip=$(public_ip)
  [ -n "$ip" ] || { warn "Couldn't find this server's public IP address; skipping the check."; return; }
  while :; do
    found=$(resolved_ips | tr '\n' ' ')
    if printf ' %s ' "$found" | grep -q " $ip "; then ok "$DOMAIN → $ip"; return; fi
    warn "$DOMAIN points to: ${found:-nothing yet}. It needs to point to this server: $ip"
    say "Add (or fix) an A record for $DOMAIN with the value ${bold}$ip${reset} at your domain's DNS provider."
    say "Changes usually show up within a few minutes, sometimes longer."
    if [ "$YES" -eq 1 ] || ! has_tty; then die "The domain doesn't point here yet. Run the installer again once it does."; fi
    ask "Press Enter to check again (or Ctrl+C to stop)" "" >/dev/null
  done
}

# ---------------------------------------------------------------------------
# The shared Caddy (studio-edge)

version_at_least() { printf '%s\n%s\n' "$2" "$1" | sort -V -C; }

install_edge() {
  step "The shared Caddy"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would install studioapps $EDGE_VERSION and start the shared Caddy)${reset}"; return; fi
  local have=""
  if command -v studioapps >/dev/null 2>&1; then have=$(studioapps version 2>/dev/null || true); fi
  if [ -n "$have" ] && [ -z "$EDGE_SCRIPT" ] && version_at_least "$have" "$EDGE_VERSION"; then
    ok "The studioapps command is already here ($have)"
    return
  fi
  local tmp sum
  tmp=$(mktemp)
  if [ -n "$EDGE_SCRIPT" ]; then
    cp "$EDGE_SCRIPT" "$tmp"
    sum=$(sha256sum "$tmp" | cut -d' ' -f1)
    [ "$sum" = "$EDGE_SHA256" ] || warn "$EDGE_SCRIPT isn't the tested studio-edge $EDGE_VERSION (SHA-256 $sum). Using it anyway, as asked."
  else
    if ! curl -fsSL --max-time 60 "$EDGE_URL" -o "$tmp"; then
      rm -f "${tmp:?}"
      die "Couldn't download the shared Caddy's script from $EDGE_URL"
    fi
    sum=$(sha256sum "$tmp" | cut -d' ' -f1)
    if [ "$sum" != "$EDGE_SHA256" ]; then
      rm -f "${tmp:?}"
      die "The shared Caddy's script from $EDGE_URL isn't the one this installer was tested with (SHA-256 $sum, expected $EDGE_SHA256). Nothing was changed."
    fi
  fi
  install -m 0755 "$tmp" /usr/local/bin/studioapps
  rm -f "${tmp:?}"
  ok "Installed the studioapps command ($(studioapps version))"
}

edge_running() { [ "$(docker inspect -f '{{.State.Running}}' "$EDGE_CONTAINER" 2>/dev/null || true)" = "true" ]; }

ensure_edge() {
  [ "$DRY_RUN" -eq 1 ] && return 0
  EDGE_WAS_RUNNING=0
  if edge_running; then EDGE_WAS_RUNNING=1; fi
  if [ -n "$ACME_EMAIL" ]; then
    studioapps edge ensure --email "$ACME_EMAIL"
  else
    studioapps edge ensure
  fi
}

# ---------------------------------------------------------------------------
# Moving an install from before 0.9.16 off its own Caddy

MOVING=0; KEPT=""; EDGE_WAS_RUNNING=0

move_off_old_caddy() {
  if [ "$OLD_STYLE" -eq 0 ] || [ "$DRY_RUN" -eq 1 ]; then return 0; fi
  step "Moving Ledger onto the shared Caddy"
  KEPT="$DIR/backups/before-shared-caddy-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$KEPT"
  chmod 700 "$KEPT"
  local f
  for f in compose.yml Caddyfile .env; do
    if [ -f "$DIR/$f" ]; then cp -p "$DIR/$f" "$KEPT/"; fi
  done
  if (cd "$DIR" && docker compose exec -T app ledgerstudio backup >/dev/null 2>&1); then  # the old image's command
    ok "Backed up the books first"
  else
    warn "Couldn't back up the books first (is Ledger running?). Carrying on: the books aren't touched."
  fi
  # Stop and remove only the old Caddy. Its certificates stay in its Docker volume.
  if ! (cd "$DIR" && docker compose stop caddy >/dev/null 2>&1 && docker compose rm -f caddy >/dev/null 2>&1); then
    undo_move "Couldn't stop Ledger's own Caddy."
  fi
  MOVING=1
  ok "Stopped Ledger's own Caddy (the old setup is kept in $KEPT)"
}

# The old Caddy's certificates go to the shared Caddy, so Let's Encrypt isn't asked again.
carry_certificates() {
  [ "$MOVING" -eq 1 ] || return 0
  local from part
  from=$(docker volume inspect -f '{{.Mountpoint}}' ledgerstudio_caddy_data 2>/dev/null || true)
  if [ -z "$from" ] || [ ! -d "$from/caddy" ]; then
    warn "Found no certificate to carry over; the shared Caddy will get a new one."
    return 0
  fi
  for part in certificates acme; do
    if [ -d "$from/caddy/$part" ]; then
      mkdir -p "$EDGE_DIR/data/caddy/$part"
      cp -an "$from/caddy/$part/." "$EDGE_DIR/data/caddy/$part/"
    fi
  done
  ok "Carried the certificate over to the shared Caddy"
}

# Something failed while moving: put the old setup back as it was.
undo_move() {
  warn "$1"
  [ -n "$KEPT" ] || die "$1"
  say "Putting the old setup back..."
  studioapps site remove "$SITE_NAME" >/dev/null 2>&1 || true
  # The shared Caddy holds ports 80 and 443. Stop it only if this run started it.
  if [ "$EDGE_WAS_RUNNING" -eq 0 ] && [ -f "$EDGE_DIR/compose.yml" ]; then
    docker compose --project-directory "$EDGE_DIR" -f "$EDGE_DIR/compose.yml" down >/dev/null 2>&1 || true
  fi
  local f
  for f in compose.yml Caddyfile .env; do
    if [ -f "$KEPT/$f" ]; then cp -p "$KEPT/$f" "$DIR/"; fi
  done
  rm -f "${DIR:?}/${SITE_NAME:?}.caddy"
  if (cd "$DIR" && docker compose up -d --remove-orphans >/dev/null 2>&1); then
    die "Ledger is back on its own Caddy, as before. Nothing else was changed."
  fi
  die "The old setup couldn't be started again. Its files are back in $DIR (copies in $KEPT): run cd $DIR && docker compose up -d"
}

# ---------------------------------------------------------------------------
# Files

write_env() {
  cat > "$DIR/.env" <<EOF
# Ledger settings, read by docker compose. Edit, then run: ledger restart
LEDGER_DOMAIN=$DOMAIN
ACME_EMAIL=$ACME_EMAIL
LEDGER_IMAGE=$IMAGE
EOF
  chmod 600 "$DIR/.env"
}

write_compose() {
  {
    printf '# Written by the Ledger installer; re-running it replaces this file.\n'
    printf '# Your settings are in .env; your data is in ./data.\nname: %s\n' "$PROJECT"
    cat <<'EOF'

services:
  app:
    image: ${LEDGER_IMAGE}
    restart: unless-stopped
    environment:
      LEDGER_BASE_URL: https://${LEDGER_DOMAIN}
      # Requests come only through the server's shared Caddy, which is always at 172.31.250.2.
      # Forwarded client addresses (used to slow down password guessing) are trusted from it only.
      LEDGER_TRUSTED_PROXIES: "172.31.250.2"
      LEDGER_BACKUP_DIR: /backups
    volumes:
      - ./data:/data
      - ./backups:/backups
    networks:
      default: {}
      studioapps:
        aliases: [@APP_HOST@]
    logging:
      driver: local
      options:
        max-size: 10m

networks:
  # The shared Caddy's network, made by `studioapps edge ensure`.
  studioapps:
    external: true
EOF
  } | sed "s/@APP_HOST@/$APP_HOST/" > "$DIR/compose.yml"
}

# Ledger's site in the shared Caddy. The `studio` snippet adds compression, HSTS and
# an access log (ledger logs access).
write_site() {
  {
    printf '# Written by the Ledger installer (%s). Re-running it replaces this file.\n' "$DIR"
    printf '%s {\n' "$DOMAIN"
    printf '\timport studio %s\n' "$SITE_NAME"
    printf '\trequest_body {\n\t\tmax_size 25MB\n\t}\n'
    if [ -n "$CADDY_EXTRA" ]; then printf '%s\n' "$CADDY_EXTRA" | sed 's/^/\t/'; fi
    printf '\treverse_proxy %s:8080\n' "$APP_HOST"
    printf '}\n'
  } > "$DIR/$SITE_NAME.caddy"
}

add_site() {
  step "Adding https://$DOMAIN to the shared Caddy"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would run studioapps site add $SITE_NAME)${reset}"; return; fi
  if ! studioapps site add "$SITE_NAME" --file "$DIR/$SITE_NAME.caddy"; then
    if [ "$MOVING" -eq 1 ]; then undo_move "The shared Caddy refused Ledger's site (see above)."; fi
    die "The shared Caddy refused Ledger's site (see above), so nothing changed there. Fix $DIR/$SITE_NAME.caddy and run the installer again."
  fi
  # The old Caddy's file has served its purpose; a copy is kept with the old setup.
  rm -f "${DIR:?}/Caddyfile"
}

write_files() {
  step "Writing the setup to $DIR"
  mkdir -p "$DIR/data" "$DIR/backups"
  write_env
  write_compose
  write_site
  if [ "$DRY_RUN" -eq 0 ]; then chown -R "$APP_UID:$APP_UID" "$DIR/data" "$DIR/backups"; fi
  chmod 700 "$DIR/backups"
  ok "compose.yml, $SITE_NAME.caddy and .env"
}

install_command() {
  local bin=/usr/local/bin/ledger cron=/etc/cron.daily/ledger-backup
  local old_bin=/usr/local/bin/ledgerstudio old_cron=/etc/cron.daily/ledgerstudio-backup
  if [ "$DRY_RUN" -eq 1 ]; then
    bin="$DIR/ledger"; cron="$DIR/ledger-backup.cron"
    old_bin="$DIR/ledgerstudio"; old_cron="$DIR/ledgerstudio-backup.cron"
  fi
  write_ctl > "$bin"
  chmod 755 "$bin"
  {
    printf '#!/bin/sh\n# Nightly Ledger backup (keeping two weeks), then a check that the books balance.\n'
    printf '%s backup --keep 14 --quiet\n' "$bin"
    printf '%s check >/dev/null 2>&1 || logger -t ledger "The nightly check found a problem: run ledger check"\n' "$bin"
  } > "$cron"
  chmod 755 "$cron"
  if [ -e "$old_bin" ] || [ -L "$old_bin" ]; then
    # Set up before the rename: the old command still works, and there's one nightly backup.
    ln -sf "$bin" "$old_bin"
    rm -f "$old_cron"
  fi
  ok "Added the 'ledger' command and a nightly backup"
}

# The `ledger` command installed on the server.
write_ctl() {
  printf '#!/usr/bin/env bash\nLEDGER_DIR=%q\nEDGE_DIR=%q\nSITE_NAME=%q\n' "$DIR" "$EDGE_DIR" "$SITE_NAME"
  cat <<'EOF'
# Manage StudioApps Ledger. Installed by the Ledger installer.
set -euo pipefail
cd "$LEDGER_DIR"
compose() { docker compose --project-directory "$LEDGER_DIR" "$@"; }
domain() { sed -n 's/^LEDGER_DOMAIN=//p; s/^LEDGERSTUDIO_DOMAIN=//p' .env | head -n 1; }

usage() {
  cat <<USAGE
Usage: ledger COMMAND

  status                     Is it running? Shows the address, and what the shared Caddy serves.
  logs [app|caddy|access]    Follow the app's log, the shared Caddy's, or Ledger's
                             access log (Ctrl+C to stop).
  update                     Get the latest version and restart. Your data is backed up first.
  backup [--keep N]          Back up the books and attachments to $LEDGER_DIR/backups.
  restore FILE               Put back a backup of the whole server, or of one set of books
                             (asks first, and keeps what's there now).
  entities                   List the sets of books on this server.
  check                      Check every entry balances and the trial balance totals zero.
  run-repeats                Make repeating invoices and bills that are due now (the app also does this hourly).
  sample EMAIL [COUNTRY]     Make a sample company to explore, owned by that login (AU, NZ, GB, US or CA).
  restart | stop | start
  reset-password EMAIL       Set a new password for someone who's locked out.
  two-factor-off EMAIL [--books]
                             Turn off two-factor login for someone who can't get their code
                             (--books: also stop their books requiring it).
  create-api-key NAME BOOKS  Create an API key for one set of books (id or name; scopes: read write).
  uninstall                  Stop Ledger and take its site off the shared Caddy.
                             The books and backups are kept in $LEDGER_DIR.
  version

The shared Caddy, which other Studio apps on this server also use, has its own command:
studioapps (try: studioapps sites).
USAGE
}

backup() {
  local args=() quiet=0 file
  while [ $# -gt 0 ]; do
    case $1 in --keep) args+=(--keep "$2"); shift 2 ;; --quiet) quiet=1; shift ;; *) shift ;; esac
  done
  file=$(compose exec -T app ledger backup "${args[@]}")
  [ "$quiet" -eq 1 ] || echo "Backed up to $LEDGER_DIR/backups/$(basename "$file")"
}

uninstall() {
  local answer
  printf 'This stops Ledger and takes https://%s off the shared Caddy.\n' "$(domain)"
  printf 'Your books and backups stay in %s. Type "uninstall" to continue: ' "$LEDGER_DIR"
  read -r answer
  [ "$answer" = "uninstall" ] || { echo "Cancelled."; exit 1; }
  backup || true
  studioapps site remove "$SITE_NAME" || true
  compose down
  rm -f /usr/local/bin/ledger /etc/cron.daily/ledger-backup /usr/local/bin/ledgerstudio /etc/cron.daily/ledgerstudio-backup
  echo "Ledger is uninstalled. Its books and backups are still in $LEDGER_DIR;"
  echo "delete that folder too if you no longer need them."
  echo "The shared Caddy keeps running for any other Studio apps (studioapps sites)."
}

restore() {
  local file=${1:-} name answer
  [ -f "$file" ] || { echo "Usage: ledger restore backups/ledger-....zip" >&2; exit 1; }
  name=$(basename "$file")
  # The app container sees backups/ as /backups: put the file there if it's elsewhere.
  if [ "$(cd "$(dirname "$file")" && pwd)" != "$LEDGER_DIR/backups" ]; then
    cp "$file" "backups/$name" && chown 10001:10001 "backups/$name"
  fi
  printf 'Restoring %s.\n' "$name"
  printf 'A backup of the whole server replaces ALL data: every set of books and every login.\n'
  printf 'A backup of one set of books replaces just those books, or adds them if they were deleted.\n'
  printf 'What is there now is backed up first.\nType "restore" to continue: '

  read -r answer
  [ "$answer" = "restore" ] || { echo "Cancelled."; exit 1; }
  compose stop app
  if compose run --rm --no-deps -T app ledger restore "/backups/$name" --yes; then
    compose start app
    echo "Open https://$(domain)"
  else
    compose start app
    echo "Nothing was changed." >&2
    exit 1
  fi
}

case ${1:-help} in
  status)
    compose ps
    printf '\nAddress: https://%s\n' "$(domain)"
    curl -fsS --max-time 5 "https://$(domain)/api/v1/health" && echo || echo "Not answering at https://$(domain) yet."
    printf '\nThe shared Caddy:\n'
    studioapps sites || true
    ;;
  logs)
    case ${2:-app} in
      caddy) docker logs -f --tail 200 studioapps-edge ;;
      access) tail -n 200 -f "$EDGE_DIR/data/logs/$SITE_NAME.log" ;;
      *) compose logs -f --tail 200 app ;;
    esac
    ;;
  update)
    backup
    compose pull --ignore-pull-failures  # an image built on this server has nothing to pull
    compose up -d --remove-orphans
    docker image prune -f >/dev/null
    echo "Updated. The database is migrated automatically on start."
    ;;
  backup) shift; backup "$@" ;;
  restore) shift; restore "$@" ;;
  check) compose exec -T app ledger check ;;
  run-repeats) compose exec -T app ledger run-repeats ;;
  sample) compose exec -T app ledger sample --email "${2:?Usage: ledger sample EMAIL [COUNTRY]}" --country "${3:-AU}" ;;
  restart) compose restart ;;
  stop) compose stop ;;
  start) compose up -d ;;
  reset-password) compose exec -T app ledger reset-password --email "${2:?Usage: ledger reset-password EMAIL}" ;;
  two-factor-off) compose exec -T app ledger two-factor-off --email "${2:?Usage: ledger two-factor-off EMAIL [--books]}" ${3:+"$3"} ;;
  create-api-key) compose exec -T app ledger create-api-key --name "${2:?Usage: ledger create-api-key NAME [BOOKS]}" --scopes "read write" ${3:+--entity "$3"} ;;
  entities) compose exec -T app ledger entities ;;
  uninstall) uninstall ;;
  version) compose exec -T app python -c "import studioapps.ledger as l; print(l.__version__)" ;;
  help|--help|-h) usage ;;
  *) usage; exit 1 ;;
esac
EOF
}

# ---------------------------------------------------------------------------

start() {
  step "Starting Ledger"
  if [ "$DRY_RUN" -eq 1 ]; then say "${dim}(dry run: would run docker compose pull and up)${reset}"; return; fi
  if ! (cd "$DIR" && docker compose pull --quiet --ignore-pull-failures && docker compose up -d --remove-orphans); then
    if [ "${MOVING:-0}" -eq 1 ]; then undo_move "Ledger didn't start behind the shared Caddy."; fi
    die "Starting failed. See: cd $DIR && docker compose logs"
  fi
  ok "Ledger is running"
}

wait_for_https() {
  [ "$DRY_RUN" -eq 1 ] && return
  say "Waiting for the HTTPS certificate (usually under a minute)..."
  local i tries=${LEDGER_HTTPS_WAIT:-${LEDGERSTUDIO_HTTPS_WAIT:-60}}  # install/server-test.sh checks for itself
  for i in $(seq 1 "$tries"); do
    if curl -fsS --max-time 5 "https://$DOMAIN/api/v1/health" >/dev/null 2>&1; then
      ok "Running at https://$DOMAIN"
      return
    fi
    sleep 3
    [ $((i % 10)) -eq 0 ] && say "${dim}still waiting...${reset}"
  done
  warn "Ledger started, but https://$DOMAIN isn't answering yet."
  say "Check the domain's A record, and that ports 80 and 443 are open in your provider's firewall."
  say "Then see what the shared Caddy says: ledger logs caddy"
}

finish() {
  printf '\n%sLedger is installed.%s\n\n' "$bold" "$reset"
  if [ "$EXISTING" -eq 1 ]; then
    say "  Open ${bold}https://$DOMAIN${reset} and log in as usual."
  else
    say "  Open ${bold}https://$DOMAIN${reset} to create your account. Do it now:"
    say "  the first person to open it becomes the owner."
  fi
  say ""
  say "  Useful commands:  ledger status | logs | update | backup"
  say "  Your data:        $DIR/data   (backed up nightly to $DIR/backups)"
  say "  The shared Caddy: studioapps sites   (other Studio apps can now join this server)"
  if [ "${MOVING:-0}" -eq 1 ]; then
    say ""
    say "  Moved onto the shared Caddy. The old setup is kept in $KEPT, and the old Caddy's"
    say "  storage in the Docker volumes ledgerstudio_caddy_data and ledgerstudio_caddy_config,"
    say "  until you remove them (docker volume rm ledgerstudio_caddy_data ledgerstudio_caddy_config)."
  fi
  say ""
}

main() {
  parse_args "$@"
  load_existing
  printf '%sStudioApps Ledger installer%s\n' "$bold" "$reset"
  check_system
  check_internet
  choose_domain
  install_docker
  check_dns
  install_edge
  move_off_old_caddy
  if ! ensure_edge; then
    if [ "${MOVING:-0}" -eq 1 ]; then undo_move "The shared Caddy didn't start (see above)."; fi
    die "The shared Caddy didn't start (see above)."
  fi
  carry_certificates
  write_files
  install_command
  start
  add_site
  wait_for_https
  finish
}

main "$@"
