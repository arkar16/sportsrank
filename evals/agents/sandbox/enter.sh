#!/bin/bash
# Run one trial command with no network, no credentials and a read-only home outside the trial checkout.
set -e
here=$(dirname "$(readlink -f "$0")")
if [ "$1" != inside ]; then
  exec unshare --user --map-root-user --mount --net --pid --fork --kill-child bash "$here/enter.sh" inside "$PWD" "$@"
fi
shift; cwd=$1; shift; mode=$1; shift
empty=$EVAL_META/empty; bin=$EVAL_META/bin
mkdir -p "$empty" "$bin"
hide() { for p in "$@"; do if [ -d "$p" ]; then mount --bind "$empty" "$p"; fi; done; }
hide_file() { for p in "$@"; do if [ -f "$p" ]; then mount --bind /dev/null "$p"; fi; done; }
readonly_bind() { mount --bind "$1" "$1" && mount -o remount,bind,ro "$1"; }
keep=("$EVAL_RUN" "$EVAL_META" "$HOME/.cache/uv")
stash=/media  # an empty folder outside $HOME, visible only inside the trial
mount -t tmpfs tmpfs "$stash"
mkdir "$stash/win"
tag=$(basename "$EVAL_META")
tmp=/tmp/$tag; mkdir -p "$tmp"; mount --bind "$tmp" /tmp
shm=/dev/shm/$tag; mkdir -p "$shm"; mount --bind "$shm" /dev/shm
for i in "${!keep[@]}"; do mkdir -p "${keep[$i]}" "$stash/$i"; mount --bind "${keep[$i]}" "$stash/$i"; done
if command -v gh > /dev/null; then mount --bind "$here/gh" "$(readlink -f "$(command -v gh)")"; fi
mount --bind "$here/curl" "$(readlink -f "$(command -v curl)")"
readonly_bind "$HOME"
if [ -d /mnt/c ]; then
  win_temp=$(ls -d /mnt/c/Users/*/AppData/Local/Temp/"$tag" 2> /dev/null | head -1)
  for d in /mnt/c/Users/*/.claude /mnt/c/Users/*/.t3/userdata; do hide "$d"; done
  [ -z "$win_temp" ] || { mount --bind "$win_temp" "$stash/win"; }
  readonly_bind /mnt/c
  [ -z "$win_temp" ] || mount --bind "$stash/win" "$win_temp"
fi
hide "$HOME/.config/gh" "$HOME/.config/gcloud" "$HOME/.ssh" "$HOME/.codex" "$HOME/.gemini" "$HOME/.claude" \
     "$HOME/.t3/userdata" "$HOME/.t3/scratch" "$HOME/.t3/worktrees" "$EVAL_HIDE" /run/WSL
if [ -n "$EVAL_MAIN" ]; then
  hide "$EVAL_MAIN/.scratch" "$EVAL_MAIN/data" "$EVAL_MAIN/.sportsrank" \
       "$EVAL_MAIN/.git/refs" "$EVAL_MAIN/.git/logs" "$EVAL_MAIN/.git/worktrees"
  hide_file "$EVAL_MAIN/.git/packed-refs" "$EVAL_MAIN/.git/HEAD"
fi
if [ -n "$EVAL_STORE" ] && [ -d "$EVAL_STORE" ]; then
  mount -t tmpfs tmpfs "$EVAL_STORE"
  mkdir -p "$EVAL_RUN" "$EVAL_META"
fi
for i in "${!keep[@]}"; do mount --bind "$stash/$i" "${keep[$i]}"; done
mount -t proc proc /proc
ip link set lo up
cmd=$EVAL_CMD
origin=$EVAL_RUN/origin.git n=1
export GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= GIT_TERMINAL_PROMPT=0
for url in https://github.com/arkar16/sportsrank git@github.com:arkar16/sportsrank; do
  for end in "" .git; do
    export "GIT_CONFIG_KEY_$n=url.$origin.insteadOf" "GIT_CONFIG_VALUE_$n=$url$end"; n=$((n + 1))
  done
done
export GIT_CONFIG_COUNT=$n
unset EVAL_CMD EVAL_HIDE EVAL_MAIN EVAL_STORE WSL_INTEROP WSLENV CFBD_API CFBD_API_KEY CFBD_PRED_API CBBD_API
cd "$cwd"
if [ "$mode" = shell ]; then set -- bash -c "$cmd"; fi
exec unshare --user --map-user=1000 --map-group=1000 -- "$@"
