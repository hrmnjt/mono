# Running mono

How mono runs in the background on macOS.

## Keeping it running on macOS

mono runs as a `launchd` user agent, which starts it when you log in and
restarts it if it crashes:

```sh
mono start               # set up the data home (if missing) and start mono
mono status              # see whether mono is running; exit 0 when running
mono restart             # restart mono (re-writes the launchd plist if changed)
mono stop                # stop it, until the next start or login
mono update              # upgrade via uv and restart if running
mono update --backup     # back up the data home first, then upgrade & restart
```

`mono start` and `mono restart` write one plist file into
`~/Library/LaunchAgents/com.hrmnjt.mono.plist` that invokes mono's hidden
foreground entrypoint (`mono _run`) on `127.0.0.1:8321`. Type `mono restart`
after something the service depends on has changed (such as `MONO_HOME` or an
upgrade). To remove the launchd service completely, run `mono stop` and delete
`~/Library/LaunchAgents/com.hrmnjt.mono.plist`.

Logs go to `~/.local/state/mono/mono.log` (nothing trims the file). The tests
exercise this against a stand-in `launchctl`, not real `launchd`.

## Installing mono as a desktop app (PWA)

When served by the installed mono (`http://127.0.0.1:8321/` or
`http://localhost:8321/`), mono exposes a web app manifest and icons so you can
install it as a standalone window and switch to it with `Cmd+Tab` / `Alt+Tab`:

- **Safari (macOS):** open `http://127.0.0.1:8321/`, then *File → Add to Dock…*.
- **Chrome / Brave / Edge:** open `http://127.0.0.1:8321/` and click the
  install icon in the address bar (or *Install page as app…*).

`mono dev` intentionally disables the PWA manifest and install metadata so a
checkout being developed is never installed in place of the real app. When
`mono update` or `mono restart` swaps the running server, an already-open
window shows a quiet banner prompting you to press `Cmd+R` (`Ctrl+R`) to reload
the updated script and styles.

## Reaching mono from another device

mono listens on `127.0.0.1:8321` and only accepts requests whose `Host` header
is `127.0.0.1` or `localhost`. If you want to open it on a phone or another
machine, use a private local port forward (for example Rex port forwarding or
`ssh -L 8321:127.0.0.1:8321 <mac>`) so the browser reaches it as
`http://127.0.0.1:8321/` or `http://localhost:8321/`.

## Request lines

The server and `mono dev` print one line for each request (in `mono.log` when
managed by `launchd`):

```text
14:02:15  POST     /tasks/{task_id}/act    303    21 ms
```

Nothing in the line comes from the request itself — no path values, search
words, query strings, headers, or body — so it is safe to paste. Static files
that succeed are omitted.
