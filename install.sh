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
# This is not part of the app. It fetches from the network, when you run it. The
# app it installs makes no request of any kind, checks for nothing by itself,
# and does not know how to update. This script never touches or chooses a data
# home: that is MONO_HOME and `mono init`, afterwards.
#
# What it keeps, in ~/.local/share/mono (or in mono/ under XDG_DATA_HOME):
#   app/          the environment; app/mono-revision names the commit in it
#   install.sh    a copy of this file, which `mono update` runs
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
    [ "$#" -eq 0 ] || die "it takes no arguments: it installs main, and nothing else"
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
        printf '%s\n' 'It has no data home yet: set MONO_HOME to a folder outside every' \
            'repository, then run: mono init'
    else
        printf '%s\n' 'If "mono serve" is running, restart it now: it still runs the code' \
            'from before.'
    fi
}

# What the launcher does, after the two lines that say where this install is.
launcher_body() {
    cat <<'EOF'

# "mono update" is the installer's. The app fetches nothing and does not know
# how to update.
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

# "mono dev", typed inside a checkout of mono, is that checkout's: the code that
# is checked out, on invented data, with the comment button when it has one. It
# is the only thing of a checkout that this command runs, and it never opens a
# data home. Anywhere else "dev" is the app's, as the rest is.
if [ "${1-}" = dev ]; then
    folder=$(pwd)
    while [ -n "$folder" ]; do
        if is_checkout "$folder"; then
            command -v uv >/dev/null 2>&1 || {
                echo 'mono: a checkout is run with uv, and uv was not found' >&2
                exit 1
            }
            shift
            cd "$folder" || exit 1
            if [ -f tools/feedback/__main__.py ]; then
                exec uv run python -m tools.feedback "$@"
            fi
            exec uv run mono dev "$@"
        fi
        [ "$folder" != / ] || break
        folder=${folder%/*}
        folder=${folder:-/}
    done
fi

exec "$dir/app/bin/mono" "$@"
EOF
}

{ main "$@"; }
