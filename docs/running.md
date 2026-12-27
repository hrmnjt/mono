# Running mono

How to keep mono running without a terminal, how to reach it from another
device, and how to look at `main` before installing it. The README has the
short version.

## Keeping it running on macOS

`mono serve` runs for as long as its terminal does. `mono server` hands mono
to launchd instead, which starts it when you log in and starts it again when
it fails:

```sh
mono server restart
mono server
mono server stop
```

- **`mono server restart`** sets up what is missing and starts it, or starts
  it again. It makes the data home when there is none. For each service it
  writes one file into `~/Library/LaunchAgents`, with the full path of the
  program in it, so nothing depends on your shell's settings. Type it again
  after something a service depends on has changed: a data home named in
  `MONO_HOME`, the preview's name, a program that moved.
- **`mono server`** says how each service is, which revision is installed,
  and what can be typed. It leaves with 0 when mono is running and so is
  every other service that is set up, and with 1 otherwise. Nothing it
  prints is your data.
- **`mono server stop`** stops them, the tunnel first. Their files stay, so
  they start again at the next `mono server restart`, and when you next log
  in. To stop them for good, also remove the `com.hrmnjt.mono*.plist` files
  from `~/Library/LaunchAgents`.
- **`mono server restart NAME`** starts one of them again: `mono`, `tunnel`
  or `preview`.

There are up to three services:

| Service | What it runs | When it is set up |
| --- | --- | --- |
| `mono` | `mono serve`, on your data, on port 8321 | Always. |
| `tunnel` | `cloudflared tunnel run` | When `cloudflared` is installed and `~/.cloudflared/config.yml` is there: see "Reaching mono from another device". |
| `preview` | `main` on invented data, on port 8322 | Once `mono update preview` has made it: see "The preview". |

Each has a log in `~/.local/state/mono/`. `mono.log` holds the line for each
request and is safe to paste. `tunnel.log` is what `cloudflared` prints, your
host names included. `preview.log` holds invented data only. Nothing trims
these files.

The tests try this against a stand-in for launchd, not the real one.

On another system `mono server` says that there is no launchd, and
`mono serve` is the command to give to whatever keeps programs running there.

## Reaching mono from another device

mono stays on this machine, with its data. To open it from a phone or another
computer, a tunnel on this machine can publish it under a host name of yours,
with a sign-in in front. The tunnel is a program of its own with a config of
its own. What follows is for Cloudflare Tunnel with Cloudflare Access, on
macOS. The steps were run end to end on 2026-12-26. Cloudflare's screens
change, so check each step as you go.

What changes when you do this:

- Pages and what you type pass through Cloudflare's network. It decrypts them
  on its side to pass them on, so it could read them. mono stores nothing
  there, and the data home stays on this machine.
- It works only while this machine is awake and both mono and the tunnel
  are running.
- Anyone who can pass the sign-in can read and change everything.

Each step ends with a check. Do not go on until it shows what it should.
`mono.example.com` stands for your host name everywhere below.

1. **Put the sign-in in place first.** In Cloudflare Zero Trust, add a
   self-hosted Access application for the host name, with a policy that
   allows only you, and a way to sign in. Note two things: the application's
   Audience (AUD) tag, and your team name. The team name is the part before
   `.cloudflareaccess.com` in the team domain that Zero Trust shows under
   Settings.
2. **Create the tunnel** on this machine with `cloudflared`, a program from
   Cloudflare that you install yourself:

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create mono
   ```

   The second command prints the tunnel's id and the path of its credentials
   file. That file is the tunnel's secret.
3. **Point it at mono and make it check the sign-in.** In
   `~/.cloudflared/config.yml`:

   ```yaml
   tunnel: <the tunnel's id>
   credentials-file: <the path `tunnel create` printed>
   ingress:
     - hostname: mono.example.com
       service: http://127.0.0.1:8321
       originRequest:
         access:
           required: true
           teamName: <your team name>
           audTag:
             - <the application's AUD tag>
     - hostname: preview.example.com
       service: http://127.0.0.1:8322
       originRequest:
         access:
           required: true
           teamName: <your team name>
           audTag:
             - <the AUD tag of the preview's application>
     - service: http_status:404
   ```

   The `access` part makes `cloudflared` verify each request's sign-in token
   before it reaches mono. Do not leave it out: it is the lock, and each
   name that is published needs one of its own. The second rule is for the
   preview: leave it out until you want one, see "The preview". The `tunnel`
   line says which tunnel this is, so `cloudflared tunnel run` needs no name,
   and that is how `mono server` runs it.

   This file is `cloudflared`'s own. Keep it wherever you keep your
   configuration, with a link at `~/.cloudflared/config.yml` if it lives
   elsewhere. mono neither reads nor checks it, so the `access` parts are
   yours to keep right. The secrets are the two files beside it, the
   credentials file and `cert.pem`: those belong in no repository.

   Then check the file. This must say `OK`:

   ```sh
   cloudflared tunnel ingress validate
   ```

4. **Tell mono the name.** In `config.toml` in the data home, set `host`
   under `[tunnel]`. A new data home already has that section, with an empty
   `host`: fill the line in. Adding a second `[tunnel]` section would make
   the file invalid.

   ```toml
   [tunnel]
   host = "mono.example.com"
   ```

   Start mono again: `mono server restart`, or `mono serve` in its
   terminal, which then says that it also answers to the tunnel host name.
   Check that it does, and that it refuses a request with no sign-in:

   ```sh
   curl -si -H "Host: mono.example.com" 127.0.0.1:8321 | head -1
   ```

   `403 Forbidden` is right. `421` means mono has not picked the name up: it
   was not started again, or it is serving another data home.
5. **Publish the name, and check the lock before opening the tunnel.**

   ```sh
   cloudflared tunnel route dns mono mono.example.com
   curl -sI https://mono.example.com | head -5
   ```

   The answer must be a `302` whose `location` is at
   `<your team name>.cloudflareaccess.com`. The sign-in answers before the
   tunnel runs, so this shows that it is in front. If the name is not found
   yet, wait a minute and ask again. On any other answer, stop and go back
   to step 1.
6. **Open the tunnel and try it.**

   ```sh
   cloudflared tunnel run
   ```

   Open the name in a private window: Cloudflare's sign-in must come before
   anything of mono's. Then change something, such as adding a task, to see
   that a write gets through. `mono doctor` warns that a tunnel is named, as
   a reminder.

Both have to be running for the name to answer. On macOS, stop the tunnel in
its terminal and type `mono server restart`: with `cloudflared` installed and
its config in place, the tunnel becomes a service beside mono, and both start
when you log in. `mono server` says how each is.

When it stops working:

| What you see | What it means |
| --- | --- |
| Cloudflare's error 1033 | The tunnel is not running. `mono server` says how it is, and `~/.local/state/mono/tunnel.log` says why. |
| Cloudflare's 502, "Unable to reach the origin service" | The tunnel is running and mono is not, or it is on another port. |
| "mono refuses a tunnel with no sign-in before it" | A request reached mono without the sign-in's header. The `access` part is missing from `config.yml`, and the Access application does not cover this host name. Stop the tunnel. |
| "mono did not answer", on a page that was open | Reload the page. The sign-in may have run out. |

The terminal where `mono serve` runs, or `~/.local/state/mono/mono.log` when
it is a service, says what reached mono: one line for each request, with the
word `tunnel` on those that came by the name, and the reason on those it
refused. No line at all means that the request never reached mono, so look at
the tunnel. "The line for each request" says what a line holds.

mono still listens on `127.0.0.1` only. With the name set, it answers requests
addressed to that one name as well, and only when they carry the token header
Cloudflare Access adds. That catches a tunnel set up with no sign-in at all.
It is a seat belt: mono does not verify the token, `cloudflared` does.

If a page looks wrong through the tunnel, turn off Cloudflare features that
rewrite pages or add scripts to them for that host name. mono's pages are
meant to arrive as mono wrote them.

## The preview

The preview is `main` on invented data: a second mono beside the one that
holds your tasks, to look at what has been merged before `mono update`
installs it. It is the development tool, running in a clone of `main`, so its
pages carry the strip that says which revision they are, and comments can be
made on them.

```sh
mono update preview
mono server restart
```

- **`mono update preview`** makes the clone beside the installed mono, in
  `~/.local/share/mono/preview`, with an environment of its own. Typed
  again, it brings the clone to the latest `main`, and starts the preview
  again when it runs as a service. The preview follows `main` only when you
  type this: nothing checks by itself.
- **`mono server restart`** then keeps it running on macOS, at
  <http://127.0.0.1:8322/>. Elsewhere, or by hand, it is
  `uv run python -m tools.dev --port 8322` in the clone.
- **The clone is not a place to work.** What is changed in it is thrown away
  for `main` at the next update. What git ignores there stays: the comments
  made on its pages, in `scratch/`.

To publish it, behind a sign-in as mono is:

1. **Give it a name at Cloudflare.** Add an Access application for the name,
   as in step 1 of "Reaching mono from another device". Add the second rule
   to `cloudflared`'s config, as in step 3, with the `access` part of that
   application. Then publish the name:

   ```sh
   cloudflared tunnel route dns mono preview.example.com
   ```

2. **Tell mono the name.** In `config.toml` in the data home, under
   `[tunnel]`. A data home made before the preview existed has no such line:
   add it there.

   ```toml
   preview = "preview.example.com"
   ```

3. **Start both again.**

   ```sh
   mono server restart
   ```

   The name is given to the preview when this is typed.

The preview answers to that name only for requests that carry the sign-in's
header, as mono does for its own. It has none of your data to show: its
tasks are invented. By hand, the name is passed as
`MONO_DEV_HOST=preview.example.com` before the command above.

## The line for each request

While it runs, `mono serve` prints one line for each request, and `mono dev`
does the same. When mono runs as a service, the lines are in
`~/.local/state/mono/mono.log`, and `mono server` says whether it is running:

```
14:02:11  GET      /{page}                 200     8 ms
14:02:15  POST     /tasks/{task_id}/act    303    21 ms  tunnel
14:02:20  GET      -                       421     0 ms  refused: wrong host
14:02:31  GET      /{page}                 500     4 ms  unexpected KeyError at mono/tasks/routes.py:214 in show
```

A line holds the time, the method, the route, the status, how long the answer
took, and the word `tunnel` when the request came by the tunnel's host name.
The route is the pattern the code names it by, such as `/tasks/{task_id}/act`,
and never the address that was asked for, so no task id is in it. `-` means
that no route was matched. A request that mono refused has the reason after
it: `wrong host`, `no sign-in token`, `another site` or `method`. One that
failed has the same safe line the error page shows. A static file that was
served gets no line.

Nothing in a line is taken from the request: not the address, a query, a
header, the host name, or anything that was typed. So these lines are safe to
paste too. After a failure, `mono dev` also prints the traceback in full. Its
data is invented, so that is safe as well.
