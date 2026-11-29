# Running LedgerStudio in VS Code

One button runs everything: setup when it's needed, the server, the web app build (rebuilt
every time you save) and the browser.

## You need

- **Python 3.12 or newer.** On a Mac, Apple's own `python3` is often older. Install one from
  python.org or with Homebrew (`brew install python@3.13`). F5 finds `python3.13`,
  `python3.12` and Homebrew's Python by itself.
- **Node.js 20 or newer** (`node --version`), from nodejs.org or `brew install node`.
- **VS Code** with the **Python** extension. VS Code offers the recommended extensions when
  you open the folder.

## Run it

1. Open the `LedgerStudio` folder in VS Code (File > Open Folder). Open the folder that has
   `.vscode`, `scripts`, `server` and `web` in it, not one of those inside it.
2. Open **Run and Debug** (⇧⌘D), pick **LedgerStudio** from the list at the top, and press
   ▶ (or F5).
3. Your browser opens at http://localhost:8090. The first visit asks you to set up the
   first login, which becomes the administrator.

The first run makes `.venv` at the top of the project and installs the server and web
packages, which takes a minute or two. After that it starts in seconds. It sets up again by
itself when `server/pyproject.toml` or `web/package-lock.json` changes.

F5 runs `scripts/dev.mjs`. It's a Node script because VS Code can always run Node, while
the Python debugger won't start until `.venv` exists. It runs `scripts/dev_setup.py`, then
the server.

Everything shows in the **Debug Console**. Lines starting `[setup]` come from setup, and
lines starting `[web]` from the web build. Edit anything in `web/src`, save, and refresh the
browser. Python changes need a restart: the green circular arrow in the debug toolbar
(⇧⌘F5).

Stop with the red square (⇧F5). The server and the web build stop with it, so the port is
free for the next run.

Your books are kept in the `data` folder at the top of the project. Delete it to start again
from nothing. To try the sample company, set up a login and choose "Explore a sample
company" on the welcome screen.

Without VS Code, the same thing from a terminal in the project folder:

```sh
node scripts/dev.mjs        # Ctrl+C stops it
```

## The launches

| Launch | What it does |
| --- | --- |
| **LedgerStudio** | The whole app on port 8090, with your books in `data`. Sets things up first if needed. |
| **LedgerStudio (fresh install in data-fresh)** | A second copy on port 8091 with its own `data-fresh` folder, for trying first-run setup without touching your books. |
| **Server (Python breakpoints)** | The app under the Python debugger, so breakpoints in `server/` work. Use it once the first F5 has made `.venv`. |
| **Tests: all** | Every server test; failures stop in the debugger. |
| **Tests: this file** | Just the test file open in the editor. |

Port 8090 lets LedgerStudio run alongside MailStudio (8080), AstrologyStudio (8100) and
BookingStudio (8120). To use another port for F5, set `LEDGERSTUDIO_PORT` before starting
VS Code. For the Python-breakpoints launch, edit `8090` in `.vscode/launch.json`.

For breakpoints: click left of a line number in any file under `server/ledgerstudio`, start
**Server (Python breakpoints)**, then do the thing in the browser that runs that line.

The Testing panel (the flask on the left) also finds and runs the tests once `.venv`
exists.

## Tasks

Terminal > Run Task... None of these are needed to run the app.

| Task | What it does |
| --- | --- |
| setup: if needed | What F5 does first, on its own |
| web: build | A production (minified) build of the web app |
| web: typecheck | Checks the web app's TypeScript |
| check: lint, types and tests | ruff, mypy and pytest: what GitHub runs on every push |

## If something goes wrong

| What you see | What to do |
| --- | --- |
| *Debug Stopped* with *Open 'launch.json'* | A Server or Tests launch is selected and `.venv` doesn't exist yet. Pick **LedgerStudio** for the first run. |
| The list has no **LedgerStudio** entry | VS Code has an old copy of the folder open. On a Mac, unzipping next to an existing folder makes `LedgerStudio 2`. Open the right one. |
| *needs Python 3.12 or newer* | Install it as above, then quit and reopen VS Code. |
| *npm isn't on the PATH* | Install Node.js, then quit and reopen VS Code so it sees it. |
| *address already in use* | Another copy is still running on 8090. Stop it, or set `LEDGERSTUDIO_PORT`. |
| The page is blank or old | Look for a `[web]` error in the Debug Console; it says which line is wrong. Then refresh with ⇧⌘R. |
| Something odd after pulling changes | Delete `.venv` and `web/node_modules`, then press F5. It sets up from scratch. |
