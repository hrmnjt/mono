# Running mono

How to keep mono running without a terminal, how to reach it from another
device, and how to look at `main` before installing it.

## Keeping it running on macOS

`mono serve` runs for as long as its terminal does. `mono server` hands mono
to launchd instead, which starts it when you log in and starts it again when
it fails:

```sh
mono server restart    # set up what is missing and start it, or start it again
mono server            # how each service is; 0 when all that is set up runs
mono server stop       # until a restart, or the next login
```

`mono server restart` writes one file for each service into
`~/Library/LaunchAgents`. Type it again after something a service depends on
has changed: a data home named in `MONO_HOME`, the preview's name, a program
that moved. `mono server restart NAME` starts one of them again. To stop them
for good, also remove the `com.hrmnjt.mono*.plist` files from that folder.

| Service | What it runs | When it is set up |
| --- | --- | --- |
| `mono` | `mono serve`, on your data, on port 8321 | Always. |
| `tunnel` | `cloudflared tunnel run` | When `cloudflared` is installed and `~/.cloudflared/config.yml` is there. |
| `preview` | `main` on invented data, on port 8322 | Once `mono update preview` has made it. |

Each has a log in `~/.local/state/mono/`, and nothing trims those files. The
tests try this against a stand-in for launchd, not the real one. On another
system, `mono serve` is the command to give to whatever keeps programs
running there.

## Reaching mono from another device

mono stays on this machine, with its data. A tunnel on this machine can
publish it under a host name of yours, with a sign-in in front. What follows
is for Cloudflare Tunnel with Cloudflare Access, the one tunnel that works
today. The steps were run end to end on 2026-12-26.

What changes when you do this: pages and what you type pass through
Cloudflare's network, which could read them. It works only while this machine
is awake. Anyone who can pass the sign-in can read and change everything.

`mono.example.com` stands for your host name below. Each step ends with a
check.

1. **Put the sign-in in place first.** In Cloudflare Zero Trust, add a
   self-hosted Access application for the host name, with a policy that
   allows only you. Note the application's Audience (AUD) tag and your team
   name.
2. **Create the tunnel:**

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create mono
   ```

   It prints the tunnel's id and the path of its credentials file, which is
   the tunnel's secret.
3. **Point it at mono and make it check the sign-in,** in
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
     - service: http_status:404
   ```

   The `access` part makes `cloudflared` verify each request's sign-in token
   before it reaches mono. It is the lock: do not leave it out. mono neither
   reads nor checks this file. This must say `OK`:

   ```sh
   cloudflared tunnel ingress validate
   ```

4. **Tell mono the name,** in `config.toml` in the data home. The section is
   already there, with an empty `host`:

   ```toml
   [tunnel]
   host = "mono.example.com"
   ```

   Start mono again with `mono server restart`, then check that it refuses a
   request with no sign-in. `403 Forbidden` is right, and `421` means mono
   has not picked the name up:

   ```sh
   curl -si -H "Host: mono.example.com" 127.0.0.1:8321 | head -1
   ```

5. **Publish the name, and check the lock before opening the tunnel.** The
   answer must be a `302` to `<your team name>.cloudflareaccess.com`:

   ```sh
   cloudflared tunnel route dns mono mono.example.com
   curl -sI https://mono.example.com | head -5
   ```

6. **Open the tunnel** with `cloudflared tunnel run`, and open the name in a
   private window: the sign-in must come before anything of mono's. Then
   stop it and type `mono server restart`, which keeps the tunnel running as
   a service beside mono.

| What you see | What it means |
| --- | --- |
| Cloudflare's error 1033 | The tunnel is not running. `~/.local/state/mono/tunnel.log` says why. |
| Cloudflare's 502 | The tunnel is running and mono is not, or it is on another port. |
| "mono refuses a tunnel with no sign-in before it" | The `access` part is missing from `config.yml`. Stop the tunnel. |
| "mono did not answer", on a page that was open | Reload the page. The sign-in may have run out. |

mono does not verify the sign-in's token: `cloudflared` does. mono only
refuses a request under that name which carries no token at all, which
catches a tunnel set up with no sign-in.

## The preview

The preview is `main` on invented data: a second mono beside the one that
holds your tasks, to look at what has been merged before `mono update`
installs it. It is `mono dev` running in a clone of `main`.

```sh
mono update preview    # make the clone, or bring it to the latest main
mono server restart    # keep it running, at http://127.0.0.1:8322/
```

The clone is in `~/.local/share/mono/preview`. It follows `main` only when
`mono update preview` is typed, and what is changed in it is thrown away
then. To publish it behind a sign-in, give it an Access application and an
ingress rule of its own, as in steps 1, 3 and 5 above with port 8322. Then
name it in `config.toml`, in the `[tunnel]` section that is already there:

```toml
preview = "preview.example.com"
```

## The line for each request

`mono serve` and `mono dev` print one line for each request. When mono runs
as a service, the lines are in `~/.local/state/mono/mono.log`:

```
14:02:11  GET      /{page}                 200     8 ms
14:02:15  POST     /tasks/{task_id}/act    303    21 ms  tunnel
14:02:20  GET      -                       421     0 ms  refused: wrong host
14:02:31  GET      /{page}                 500     4 ms  unexpected KeyError at mono/tasks/routes.py:214 in show
```

The route is the pattern the code names it by, never the address that was
asked for. Nothing in a line is taken from the request, so these lines are
safe to paste. No line at all means that the request never reached mono.
