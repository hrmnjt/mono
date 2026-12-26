#!/bin/sh
# Install mono for real use, apart from any checkout, or update it.
#
#   curl -fsSL RAW-ADDRESS-OF-THIS-FILE | sh -s -- ADDRESS-OF-THE-REPOSITORY
#   sh install.sh [ADDRESS-OF-THE-REPOSITORY]
#   mono update                          once it is installed
#
# The address is what `git clone` takes: a URL, or a folder on this machine. It
# is remembered, so an update needs none. The repository does not name where it
# lives: the first time, you say.
#
# What is installed is `main` as that address has it, never a checkout: a branch
# that is being worked on must not reach a real data home. This script clones
# `main` into a temp folder and hands over to the install.sh in that clone, so a
# commit is always installed by its own installer. The code, with exactly the
# dependencies in uv.lock and nothing for development, goes into an environment
# of its own. A launcher becomes the `mono` command: `mono update` runs this
# installer again, and everything else is the app.
#
# This is not part of the app. It fetches from the network, when you run it. The
# app it installs makes no request of any kind, checks for nothing by itself,
# and does not know how to update. This script never touches or chooses a data
# home: that is MONO_HOME and `mono init`, afterwards.
#
# What it keeps, in ~/.local/share/mono (or in mono/ under XDG_DATA_HOME):
#   app/          the environment; app/mono-revision names the commit in it
#   install.sh    a copy of this file, which `mono update` runs
#   source        the address
# The launcher is ~/.local/bin/mono. MONO_INSTALL_DIR and MONO_INSTALL_BIN name
# another folder for each of the two.
#
# Everything below is inside functions and the last line starts them, so a
# download that was cut off part-way does nothing.

MARK='# The mono launcher, written by install.sh: "mono update", and the app for the rest.'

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

# Fetch main from the address, and let the installer that came with it install it.
main() {
    set -eu
    dir=${MONO_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mono}
    bin=${MONO_INSTALL_BIN:-$HOME/.local/bin}
    launcher=$bin/mono
    if [ "${1-}" = --this-tree ]; then # how the first half of a run starts the second
        install_this_tree "$2" "$3"
        return 0
    fi
    [ "$#" -le 1 ] || die "it takes one address at most: sh install.sh [ADDRESS]"
    for tool in git uv; do
        command -v "$tool" >/dev/null 2>&1 ||
            die "\`$tool\` was not found, so nothing was installed"
    done
    address=${1-}
    if [ -z "$address" ] && [ -f "$dir/source" ]; then
        address=$(cat "$dir/source")
    fi
    [ -n "$address" ] ||
        die "say where the repository is, a URL or a folder: sh install.sh ADDRESS"
    if [ -d "$address" ]; then # a folder is remembered by its full name
        address=$(cd "$address" && pwd)
    fi
    launcher_is_ours

    tmp=$(mktemp -d "${TMPDIR:-/tmp}/mono-install.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' HUP TERM
    git clone --quiet --depth 1 --no-local --branch main -- "$address" "$tmp/mono" </dev/null ||
        die "\`git\` could not fetch main from that address, and said why above"
    [ -f "$tmp/mono/install.sh" ] || die "main at that address has no install.sh"
    MONO_INSTALL_DIR=$dir MONO_INSTALL_BIN=$bin \
        sh "$tmp/mono/install.sh" --this-tree "$tmp/mono" "$address" </dev/null
}

# The install itself, from the tree this file came in: a clone of main.
install_this_tree() {
    tree=$1
    address=$2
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
    printf '%s\n' "$address" >"$dir/source"

    # Both are written beside and renamed. `mono update` is still running the copy of
    # this file from before, and a launcher is never left half written.
    cp "$tree/install.sh" "$dir/install.sh.new"
    mv -f "$dir/install.sh.new" "$dir/install.sh"
    mkdir -p "$bin"
    cat >"$launcher.new" <<EOF
#!/bin/sh
$MARK
# The app fetches nothing and does not know how to update. The installer does.
if [ "\${1-}" = update ]; then
    shift
    MONO_INSTALL_DIR=$(quoted "$dir")
    MONO_INSTALL_BIN=$(quoted "$bin")
    export MONO_INSTALL_DIR MONO_INSTALL_BIN
    exec sh $(quoted "$dir/install.sh") "\$@"
fi
exec $(quoted "$dir/app/bin/mono") "\$@"
EOF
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
    if [ "$first" = yes ]; then
        printf '%s\n' 'It has no data home yet: set MONO_HOME to a folder outside every' \
            'repository, then run: mono init'
    else
        printf '%s\n' 'If "mono serve" is running, restart it now: it still runs the code' \
            'from before.'
    fi
}

main "$@"
