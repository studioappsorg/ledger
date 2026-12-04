# Installing Ledger

On a fresh Ubuntu or Debian server (1 GB of memory is plenty):

```sh
curl -fsSL https://getstudioapps.com/ledger | sudo bash
```

Before you run it, point an address at the server: in your domain's DNS settings add an
**A record** for, say, `books.yourbusiness.com` with the server's IP address. The installer
checks it, installs Docker if needed, starts Ledger behind the server's shared
[Caddy](https://caddyserver.com) (which gets and renews the HTTPS certificate), and tells you
where to create your account.

Then open the address: the first person to open it becomes the owner, and **Set up my books**
picks the country pack (AU, NZ or US) that sets up the accounts and tax codes.

## The shared Caddy

Ledger runs behind the server's **shared Caddy** (the `studioapps` command, from
[studio-edge](https://github.com/studioappsorg/studio-edge)), which every Studio app on the
server uses. It holds ports 80 and 443 and gets each app's certificate, so Campaign,
AstrologyStudio and the other Studio apps can be installed on the same server, in any order,
each at its own address. `studioapps sites` lists what it serves.

New installs go in `/opt/studioapps/ledger`.

A server set up before the rename to Ledger (0.10), as LedgerStudio, carries on as it is:
`ledgerstudio update` moves it to Ledger, and releases are published under both image names.
Running the installer again keeps it in `/opt/studioapps/ledgerstudio`, with its Docker project,
its site on the shared Caddy and its address there unchanged, and adds the `ledger` command
(`ledgerstudio` still works too).

An install from before 0.9.16 stays in
`/opt/ledgerstudio`, and running the installer again moves it onto the shared Caddy:

- it backs up the books, and keeps the old setup in `backups/before-shared-caddy-<date>`;
- it stops Ledger's own Caddy and carries its certificate over, so Let's Encrypt isn't
  asked again;
- if any step fails, it puts the old setup back and says so.

The old Caddy's storage stays in the Docker volumes `ledgerstudio_caddy_data` and
`ledgerstudio_caddy_config` until you remove them with `docker volume rm`.

## Day to day

| Command | What it does |
| --- | --- |
| `ledger status` | Is it running? Also lists what the shared Caddy serves. |
| `ledger update` | Back up, get the latest version, restart. The database is migrated automatically. |
| `ledger backup` | Back up the books and attachments to one zip in the `backups` folder |
| `ledger restore FILE` | Put a backup back: of the whole server (replaces everything), or of one set of books (replaces those books, or brings back deleted ones). It asks first, checks the backup balances, and saves what's there before replacing it. |
| `ledger entities` | List the sets of books on the server |
| `ledger check` | Check every entry balances and the trial balance totals zero |
| `ledger logs [app\|caddy\|access]` | Follow the app's log, the shared Caddy's, or Ledger's access log |
| `ledger reset-password EMAIL` | For someone who's locked out |
| `ledger create-api-key NAME [BOOKS]` | A key for the API, for one set of books (name or id; needed when there's more than one) |
| `ledger uninstall` | Stop Ledger and take its site off the shared Caddy. The books and backups are kept. |

Every night the server backs up everything (two weeks are kept) and checks every set of
books; a failed check is written to the system log. An owner can also download a backup of
their books at any time from **Settings → Backups** in the app, and restore it on any
Ledger server with `ledger restore`. When books are deleted in the app, a final
backup of them is kept in the backups folder (it isn't pruned), so `ledger restore`
can bring them back.

Copy the `backups` folder off the server now and then (or turn on your hosting
provider's snapshots): a backup on the same server doesn't help if the server is lost.

## What's where

```
/opt/studioapps/ledger/   (/opt/studioapps/ledgerstudio from before the rename,
                          /opt/ledgerstudio from before 0.9.16)
  .env               your address and the image version (edit, then `ledger restart`)
  compose.yml        the Ledger container (rewritten by the installer)
  ledger.caddy       Ledger's site in the shared Caddy (ledgerstudio.caddy before the rename)
  data/              logins (ledgerstudio.db: the file keeps its name) and each set of books
  backups/           nightly backups, and any you make

/opt/studioapps/edge/           the shared Caddy: certificates, and every app's site file
```

## Options

```sh
curl -fsSL https://getstudioapps.com/ledger \
  | sudo bash -s -- --domain books.example.com --email you@example.com --yes
```

`--domain`, `--email` (for certificate notices), `--dir`, `--image`, `--yes` (no questions),
`--skip-dns-check`, `--dry-run` (write the files only), `--caddy-extra TEXT` (extra lines for
Ledger's site in Caddy, such as a `tls` block) and `--edge-script FILE` (install the
shared Caddy's script from a local copy). Running the installer again keeps your data and
settings.

## For maintainers

### Releasing

```sh
# 1. Set the version in server/pyproject.toml, server/studioapps/ledger/__init__.py and web/package.json
git commit -am "Version 0.7.0" && git push
# 2. Tag it; pushing the tag starts .github/workflows/release.yml
git tag -a v0.7.0 -m "Ledger 0.7.0"
git push origin v0.7.0
```

**In the browser:** GitHub → Actions → **Release** → **Run workflow**, keep *Use workflow from* on `main`, type the version (as in `server/pyproject.toml`, no `v`) and run it. The release makes the tag on that commit. It first checks the version matches the code and isn't released yet.

The release workflow runs all the checks (`ci.yml`, including a shellcheck and dry run of the
installer), builds the image for amd64 and arm64, pushes it to `ghcr.io/studioappsorg/ledger`
(tags `0.7.0`, `0.7`, `latest`, and from 1.0 on also the major version), then creates a
GitHub release with `install.sh` and its SHA-256 checksum attached, which is what the
`releases/latest/download/install.sh` address serves. A tag with a suffix, like
`v1.0.0-rc.1`, becomes a pre-release and never moves `latest`. The first time, make the
package public: GitHub → Packages → ledger → Package settings → Change visibility.

The installer's public address is `https://getstudioapps.com/ledger`. It's a redirect, so
nothing has to be hosted there: point it at
`https://github.com/studioappsorg/ledger/releases/latest/download/install.sh` (a 302, so it
always follows the latest release). `curl -L` follows redirects, which is why the command
uses `-fsSL`. `getapps.studio/ledger` can redirect to the same place.

### The shared Caddy's script

The installer pins the version of studio-edge's `edge.sh` it was tested with (`EDGE_VERSION`
and `EDGE_SHA256` near its top) and downloads it from that version's GitHub release. CI checks
the published file still matches. To move to a newer one, run the server test below with it
(`--edge-script`), then change both values.

### Testing the installer

`install/server-test.sh` runs the real installer against Docker and the shared Caddy, on a
throwaway VM (it takes over ports 80 and 443):

```sh
docker build -f server/Dockerfile -t ledger-test .
sudo install/server-test.sh --image ledger-test --i-understand
```

Its 14 checks cover a fresh install, a second run, sharing the server with another app,
uninstalling, moving a 0.9.15 install (same certificate, same data), a failed move being put
back, and another container holding port 443. Sites use Caddy's own certificate authority, so
it needs no real domain.

### The image version

The installer runs `:latest` until 1.0. At 1.0, change `DEFAULT_IMAGE` in `install.sh` to `:1`.
Existing installs keep the image named in their `.env`.
