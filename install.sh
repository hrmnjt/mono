#!/bin/sh
# Install mono for real use, apart from any checkout, or update it.
#
# The first time, this file is fetched and piped to sh: the README has that
# line. Once mono is installed, `mono update` runs it again.
#
# What is installed is `main` of the repository named below, never a checkout:
# a branch that is being worked on must not reach a real data home. This script
# clones `main` into a temp folder and hands over to the install.sh in that
# clone, so a commit is always installed by its own installer. The code, with
# exactly the dependencies in uv.lock and nothing for development, goes into an
# environment of its own. A launcher becomes the `mono` command.
#
# This fetches from the network, when you run it and at no other time. The app
# it installs checks for nothing by itself. This script never touches a data
# home: that is `mono init`, afterwards.
#
# The launcher it writes hands on what is typed: `mono update` to this script,
# `mono dev` to the development tool of the checkout it is typed in, and
# everything else to the app. See launcher_body at the end.
#
# `mono update preview` is this script too, with the one word `preview`. It
# makes or updates a second copy of main, a clone with its own environment, to
# look at main on invented data before it is installed: see preview below.
# After either, a service that `mono server` keeps running is started again.
#
# What it keeps, in ~/.local/share/mono (or in mono/ under XDG_DATA_HOME):
#   app/          the environment; app/mono-revision names the commit in it
#   install.sh    a copy of this file, which `mono update` runs
#   preview/      the clone of main that `mono update preview` makes
# The launcher is ~/.local/bin/mono. MONO_INSTALL_DIR and MONO_INSTALL_BIN name
# another folder for each of the two.
#
# MONO_INSTALL_FROM names another repository to take `main` from, a URL or a
# folder: for a fork, and for the tests. It is read on every run and never
# remembered, so `mono update` needs it too.
#
# Everything below is inside functions and the last line starts them, so a
# download that was cut off part-way does nothing. That line is in braces, so
# that it does nothing either until all of it has arrived.

REPOSITORY=https://github.com/hrmnjt/mono
MARK='# The mono launcher, written by install.sh.'
PREVIEW_MARK=made-by-mono-update-preview # a file in the preview clone's .git

die() {
    printf 'install: %s\n' "$*" >&2
    exit 1
}

# One word that a shell reads back as exactly this text, whatever is in it.
quoted() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

# The launcher's place has to be free, or to hold a launcher of ours or a link.
launcher_is_ours() {
    if [ -L "$launcher" ] || [ ! -e "$launcher" ]; then
        return 0
    fi
    if [ -f "$launcher" ] && grep -Fxq -- "$MARK" "$launcher"; then
        return 0
    fi
    die "$launcher is already there and is not mono's launcher; it was left as it is"
}

# Fetch main, and let the installer that came with it install it.
main() {
    set -eu
    dir=${MONO_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mono}
    bin=${MONO_INSTALL_BIN:-$HOME/.local/bin}
    launcher=$bin/mono
    if [ "${1-}" = --this-tree ]; then # how the first half of a run starts the second
        install_this_tree "$2"
        return 0
    fi
    if [ "$#" -eq 1 ] && [ "$1" = preview ]; then
        preview
        return 0
    fi
    [ "$#" -eq 0 ] ||
        die "it takes no arguments, or the one word preview: it installs main, and nothing else"
    for tool in git uv; do
        command -v "$tool" >/dev/null 2>&1 ||
            die "\`$tool\` was not found, so nothing was installed"
    done
    launcher_is_ours

    tmp=$(mktemp -d "${TMPDIR:-/tmp}/mono-install.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' HUP TERM
    git clone --quiet --depth 1 --no-local --branch main -- \
        "${MONO_INSTALL_FROM:-$REPOSITORY}" "$tmp/mono" </dev/null ||
        die "\`git\` could not fetch main, and said why above"
    [ -f "$tmp/mono/install.sh" ] || die "the main that was fetched has no install.sh"
    MONO_INSTALL_DIR=$dir MONO_INSTALL_BIN=$bin \
        sh "$tmp/mono/install.sh" --this-tree "$tmp/mono" </dev/null
}

# The install itself, from the tree this file came in: a clone of main.
install_this_tree() {
    tree=$1
    launcher_is_ours
    if [ -f "$dir/app/mono-revision" ]; then first=no; else first=yes; fi
    mkdir -p "$dir"
    (
        unset VIRTUAL_ENV # uv is told where the environment goes; an active one is not it
        UV_PROJECT_ENVIRONMENT=$dir/app uv sync --locked --no-dev --no-editable \
            --reinstall-package mono --project "$tree"
    ) || die "\`uv\` failed, and said why above. The install is not complete:" \
        "run this again once that is put right"
    revision=$(git -C "$tree" rev-parse --short=7 HEAD)
    printf '%s\n' "$revision" >"$dir/app/mono-revision"

    # Both are written beside and renamed. `mono update` is still running the copy of
    # this file from before, and a launcher is never left half written.
    cp "$tree/install.sh" "$dir/install.sh.new"
    mv -f "$dir/install.sh.new" "$dir/install.sh"
    mkdir -p "$bin"
    {
        printf '%s\n' '#!/bin/sh' "$MARK"
        printf 'dir=%s\nbin=%s\n' "$(quoted "$dir")" "$(quoted "$bin")"
        launcher_body
    } >"$launcher.new"
    chmod 755 "$launcher.new"
    if [ -L "$launcher" ]; then
        rm -f "$launcher"
    fi
    mv -f "$launcher.new" "$launcher"

    # A mono that launchd keeps running is started again, on the code that is installed
    # now. Nothing is set up by this: a mono that is not such a service is left alone.
    restarted=
    if [ "$first" = no ]; then
        restarted=$("$dir/app/bin/mono" server restart mono --if-running) || restarted=
    fi

    printf 'Installed mono at %s, from main, in %s.\n' "$revision" "$dir/app"
    printf 'The mono command is %s. To update: mono update\n' "$launcher"
    case ":$PATH:" in
        *":$bin:"*) ;;
        *) printf 'That folder is not on your PATH: add it, or run %s by its full name.\n' \
            "$launcher" ;;
    esac
    if [ -n "${MONO_INSTALL_FROM-}" ]; then
        printf '%s\n' 'It came from where MONO_INSTALL_FROM says. Set that for "mono update" too,' \
            "or the update comes from $REPOSITORY."
    fi
    if [ "$first" = yes ]; then
        printf '%s\n' 'Next, make its data home: mono init' \
            'That is ~/.local/share/mono-data, unless MONO_HOME names another folder.' \
            'Then "mono serve" starts it. On macOS, "mono server restart" does both, and' \
            'keeps it running from when you log in.'
    elif [ -n "$restarted" ]; then
        printf '%s\n' "$restarted"
    else
        printf '%s\n' 'If "mono serve" is running, restart it now: it still runs the code' \
            'from before.'
    fi
}

# `mono update preview`: a clone of main beside the installed mono, with an environment
# of its own. `mono server` runs the development tool in it, so it serves main on
# invented data. It follows main only when this is typed.
preview() {
    for tool in git uv; do
        command -v "$tool" >/dev/null 2>&1 ||
            die "\`$tool\` was not found, so the preview was left as it is"
    done
    [ -f "$dir/app/mono-revision" ] ||
        die "mono is not installed in $dir yet, and the preview goes beside it"
    from=${MONO_INSTALL_FROM:-$REPOSITORY}
    clone=$dir/preview
    trap 'exit 130' INT
    trap 'exit 143' HUP TERM
    if [ -e "$clone" ] || [ -L "$clone" ]; then
        # What is in the clone is thrown away for main. So it has to be the clone this
        # made, of that same repository, and nothing else that happens to be there.
        if [ -L "$clone" ] || [ ! -f "$clone/.git/$PREVIEW_MARK" ] ||
            [ "$(git -C "$clone" remote get-url origin 2>/dev/null)" != "$from" ]; then
            die "$clone is not the preview that this made from $from; it was left as it is." \
                "To start over, remove that folder and run this again"
        fi
        git -C "$clone" fetch --quiet --depth 1 origin main </dev/null ||
            die "\`git\` could not fetch main, and said why above"
        git -C "$clone" reset --quiet --hard FETCH_HEAD
        first=no
    else
        rm -rf "$clone.new"
        git clone --quiet --depth 1 --no-local --branch main -- "$from" "$clone.new" </dev/null ||
            die "\`git\` could not fetch main, and said why above"
        : >"$clone.new/.git/$PREVIEW_MARK"
        mv "$clone.new" "$clone"
        first=yes
    fi
    (
        # The environment is the clone's own .venv, which is what launchd's uv will use:
        # a service is not told what this shell is.
        unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
        cd "$clone" && uv sync --locked
    ) || die "\`uv\` failed, and said why above. The preview has main's code, and its" \
        "environment is not complete: run this again once that is put right"
    revision=$(git -C "$clone" rev-parse --short=7 HEAD)
    printf 'The preview is main at %s, in %s.\n' "$revision" "$clone"

    restarted=$("$dir/app/bin/mono" server restart preview --if-running) || restarted=
    if [ -n "$restarted" ]; then
        printf '%s\n' "$restarted"
    elif [ "$first" = yes ]; then
        printf '%s\n' 'Next: "mono server restart" starts it, at http://127.0.0.1:8322/ on this' \
            'machine, and keeps it running from when you log in.' \
            'To publish it as well, behind your sign-in: in config.toml in the data home, set' \
            'preview under [tunnel] to its host name. In the config of cloudflared, add a rule' \
            'for that name that goes to http://127.0.0.1:8322, with an access block of its own.' \
            'Then: mono server restart'
    else
        printf '%s\n' 'It is not running. "mono server restart" starts it.'
    fi
}

# What the launcher does, after the two lines that say where this install is.
launcher_body() {
    cat <<'EOF'

# "mono update" and "mono update preview" are the installer's: it fetches main,
# when one of them is typed.
if [ "${1-}" = update ]; then
    shift
    MONO_INSTALL_DIR=$dir
    MONO_INSTALL_BIN=$bin
    export MONO_INSTALL_DIR MONO_INSTALL_BIN
    exec sh "$dir/install.sh" "$@"
fi

# Whether a folder is a checkout of mono: its project is mono, and the code is
# beside it.
is_checkout() {
    [ -d "$1/src/mono" ] && [ -f "$1/pyproject.toml" ] &&
        sed -n '/^\[project\]/,/^\[/p' "$1/pyproject.toml" |
        grep -Eq '^name[[:space:]]*=[[:space:]]*"mono"'
}

# The checkout this was typed in: the folder itself, or the nearest one above it.
checkout() {
    folder=$(pwd)
    while ! is_checkout "$folder"; do
        [ "$folder" != / ] || return 1
        folder=${folder%/*}
        folder=${folder:-/}
    done
    printf '%s\n' "$folder"
}

# Whether a "mono dev real" is running now: the copy it serves names the
# launcher that keeps it, and that one is still there.
in_use() {
    [ -f "$copy/kept-by" ] || return 1
    keeper=$(cat "$copy/kept-by")
    case $keeper in
        '' | *[!0-9]*) return 1 ;;
    esac
    kill -0 "$keeper" 2>/dev/null
}

# "mono dev" is the development tool of the checkout it is typed in: the code
# that is checked out there, served on invented data. "mono dev check" runs
# what a pull request is held to. The tool is run with uv, in the checkout, and
# is never told where the data home is. It is the only thing of a checkout that
# this command runs.
if [ "${1-}" = dev ]; then
    shift
    root=$(checkout) || {
        echo 'mono dev: this is not inside a checkout of mono; type it in one' >&2
        exit 2
    }
    [ -f "$root/tools/dev/__main__.py" ] || {
        echo 'mono dev: this checkout is from before the tool; bring it up to date with main' >&2
        exit 2
    }
    command -v uv >/dev/null 2>&1 || {
        echo 'mono dev: a checkout is run with uv, and uv was not found' >&2
        exit 1
    }
    # The one place a copy of the data home is ever put. One that was left
    # behind is removed whenever "mono dev" starts.
    copy=${TMPDIR:-/tmp}
    copy=${copy%/}/mono-dev-real-$(id -u)
    if [ "${1-}" != real ]; then
        in_use || rm -rf "$copy"
        unset MONO_HOME
        cd "$root" || exit 1
        exec uv run python -m tools.dev "$@"
    fi

    # "mono dev real" is for an emergency: a bug that does not show on invented
    # data. The installed mono makes a whole copy of the data home, which names
    # no tunnel host. The checkout's tool is given the copy and nothing else,
    # and the copy is removed when the tool stops, however it stops.
    shift
    if in_use; then
        echo 'mono dev real: one is running already, and there is one copy at a time' >&2
        echo "If none is, remove $copy and type this again." >&2
        exit 1
    fi
    rm -rf "$copy"
    trap 'rm -rf "$copy"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' HUP TERM
    "$dir/app/bin/mono" backup --to "$copy" >/dev/null || {
        echo 'mono dev real: the installed mono could not make the copy, and said why above' >&2
        exit 1
    }
    echo "$$" >"$copy/kept-by"
    (
        unset MONO_HOME
        cd "$root" || exit 1
        uv run python -m tools.dev real "$copy" "$@"
    )
    exit "$?"
fi

exec "$dir/app/bin/mono" "$@"
EOF
}

{ main "$@"; }
