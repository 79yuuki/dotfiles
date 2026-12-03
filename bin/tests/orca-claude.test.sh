#!/usr/bin/env bash
# Tests for bin/orca-claude: when it drops the Artifact tool (physical cwd under ~/orca/workspaces),
# that it is a pure pass-through (arguments, stdin bytes, exit code, stderr, fd 7, same process via
# exec, nothing extra on stdout), and how it finds the real claude.
# A fake claude prints what it received. PATH is minimal, so the wrapper runs on /bin/sh. PWD is
# passed as a shell would (the logical path, symlinks unresolved). Each run goes through a watchdog
# (perl: own process group, SIGKILL to the group after 20 s), so a wrapper that loops (e.g. execs itself) fails instead of hanging;
# alarm() alone did not stop an exec loop here.
# Usage: bash bin/tests/orca-claude.test.sh

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d /tmp/orca-claude-test.XXXXXX)" || exit 1
[[ -d "$T" ]] || exit 1
trap 'rm -rf "$T"' EXIT
PASS=0
FAIL=0
H="$T/home"
WRAP="${ORCA_CLAUDE_UNDER_TEST:-$REPO/bin/orca-claude}"
CMD="$WRAP"   # what is executed (a case may point it at a symlink or a relative path)
RUNNER=""     # optional shell to run it with, e.g. dash
WATCHDOG='my $p=fork; unless($p){setpgrp(0,0); exec { $ARGV[0] } @ARGV; exit 127} $SIG{ALRM}=sub{kill 9,-$p; waitpid($p,0); print STDERR "timeout\n"; exit 124}; alarm 20; waitpid($p,0); exit($?&127 ? 128+($?&127) : $?>>8)'

fake_claude() { # path label [mode]   mode: 0 = not executable
  mkdir -p "$(dirname "$1")"
  cat > "$1" <<EOF2
#!/bin/sh
printf '%s artifact=%s argc=%s' "$2" "\${CLAUDE_CODE_DISABLE_ARTIFACT-unset}" "\$#"
for a in "\$@"; do printf ' [%s]' "\$a"; done
printf ' stdin=%s\n' "\$(od -An -tx1 | tr -d ' \n')"
[ -n "\$FAKE_PARENT" ] && printf 'parent=%s\n' "\$(ps -o args= -p "\$PPID")"
[ -n "\$FAKE_STDERR" ] && echo "\$FAKE_STDERR" >&2
[ -n "\$FAKE_FD7" ] && echo "\$FAKE_FD7" >&7
exit "\${FAKE_RC:-0}"
EOF2
  if [[ "${3:-1}" == 0 ]]; then chmod -x "$1"; else chmod +x "$1"; fi
}

mkdir -p "$H/orca/workspaces/repo/branch" "$H/.orca/bots/example-bot" "$T/outside" "$H/orca/workspaces/elsewhere"
fake_claude "$H/.local/bin/claude" real

run() { # cwd stdin [env assignments...] -- args...   (HOME=$H, PATH minimal unless overridden)
  local cwd="$1" in="$2"; shift 2
  local envs=(); while [[ "$1" != -- ]]; do envs+=("$1"); shift; done; shift
  (cd "$cwd" && printf '%s' "$in" | env -i HOME="$H" PWD="$cwd" PATH=/usr/bin:/bin "${envs[@]}" \
    /usr/bin/perl -e "$WATCHDOG" $RUNNER "$CMD" "$@" 2>"$T/err" 7>"$T/fd7"; echo "rc=$?")
}

exp() { # label artifact stdin_hex rc [args...]  -> what the fake prints, then rc
  local label="$1" art="$2" hex="$3" rc="$4"; shift 4
  local s="$label artifact=$art argc=$#" a
  for a in "$@"; do s+=" [$a]"; done
  printf '%s stdin=%s\nrc=%s' "$s" "$hex" "$rc"
}

ok() { PASS=$((PASS+1)); echo "PASS $1"; }
ng() { FAIL=$((FAIL+1)); echo "FAIL $1 (got: $2)"; }

check() { # name expected cwd stdin [env...] -- args...
  local name="$1" expected="$2"; shift 2
  local got; got="$(run "$@")"
  if [[ "$got" == "$expected" ]]; then ok "$name"; else ng "$name" "$got"; fi
}

W="$H/orca/workspaces/repo/branch"

# --- when the flag is set
check "作業場所の中ならフラグを立てる" "$(exp real 1 '' 0)" "$W" "" --
check "作業場所の奥のフォルダでも立てる" "$(exp real 1 '' 0)" "$W/." "" --
check "ホームでは立てない" "$(exp real unset '' 0)" "$H" "" --
check "bot の作業場所では立てない" "$(exp real unset '' 0)" "$H/.orca/bots/example-bot" "" --
check "workspaces そのものは作業場所ではない" "$(exp real unset '' 0)" "$H/orca/workspaces" "" --
check "名前だけ似た別のフォルダでは立てない" "$(exp real unset '' 0)" "$T/outside" "" --
mkdir -p "$H/orca/workspaces-old/x"
check "workspaces-old のような前方一致では立てない" "$(exp real unset '' 0)" "$H/orca/workspaces-old/x" "" --

ln -s "$T/outside" "$H/orca/workspaces/elsewhere/link"
ln -s "$W" "$H/.orca/bots/example-bot/into-workspace"
check "作業場所の中の symlink が外を指すなら立てない（実際の場所で判定）" "$(exp real unset '' 0)" "$H/orca/workspaces/elsewhere/link" "" --
check "bot の側の symlink が作業場所を指すなら立てる（実際の場所で判定）" "$(exp real 1 '' 0)" "$H/.orca/bots/example-bot/into-workspace" "" --

fake_claude "$T/emptyhome/.local/bin/claude" real
check "workspaces が無いホームでは立てず、claude は動く（空の root が全てに一致しない）" "$(exp real unset '' 0)" "/" "" HOME="$T/emptyhome" --
check "持ち主が 0 にしていればそのまま" "$(exp real 0 '' 0)" "$W" "" CLAUDE_CODE_DISABLE_ARTIFACT=0 --
check "持ち主が空にしていればそのまま" "$(exp real '' '' 0)" "$W" "" CLAUDE_CODE_DISABLE_ARTIFACT= --

# --- pass-through
check "引数（空白・空文字・] [ を含む）、標準入力のバイト列、終了コードをそのまま渡す" \
  "$(exp real 1 68656c6c6f0a0a 3 -p --output-format stream-json 'a b' '' 'c] [d')" \
  "$W" $'hello\n\n' FAKE_RC=3 -- -p --output-format stream-json 'a b' '' 'c] [d'

got="$(run "$W" "" FAKE_PARENT=1 --)"
if [[ "$got" == *"parent="*perl* ]]; then ok "exec で置き換わる（claude の親は起動した側で、wrapper が残らない）"; else ng "exec で置き換わる" "$got"; fi

run "$W" "" FAKE_STDERR=boom -- > /dev/null
if [[ "$(cat "$T/err")" == boom ]]; then ok "claude の stderr をそのまま通す"; else ng "stderr" "$(cat "$T/err")"; fi

run "$W" "" FAKE_FD7=seven -- > /dev/null
if [[ "$(cat "$T/fd7")" == seven ]]; then ok "継承した fd 7 を閉じない"; else ng "fd 7" "$(cat "$T/fd7")"; fi

# --- finding the real claude (no claude under HOME from here on)
rm "$H/.local/bin/claude"
fake_claude "$T/bin1/claude" path1
fake_claude "$T/bin2/claude" path2
fake_claude "$T/bin0/claude" path0 0
fake_claude "$T/sp ace/claude" space
mkdir -p "$T/g*lob"; fake_claude "$T/gXlob/claude" wrong-glob
mkdir -p "$T/self"; ln -s "$WRAP" "$T/self/claude"
mkdir -p "$T/cwdbin"; fake_claude "$T/cwdbin/claude" cwd-claude; fake_claude "$T/cwdbin/-tools/claude" dash-claude

check "~/.local/bin/claude が無ければ PATH の claude" "$(exp path1 1 '' 0)" "$W" "" PATH="$T/bin1:$T/bin2:/usr/bin:/bin" --
check "実行できない候補は飛ばす" "$(exp path2 1 '' 0)" "$W" "" PATH="$T/bin0:$T/bin2:/usr/bin:/bin" --
check "PATH の空白は文字どおり、グロブ文字は展開しない" "$(exp space 1 '' 0)" "$W" "" PATH="$T/g*lob:$T/sp ace:/usr/bin:/bin" --
check "PATH 上の自分自身（symlink）は飛ばして次の claude" "$(exp path2 1 '' 0)" "$W" "" PATH="$T/self:$T/bin2:/usr/bin:/bin" --

CMD=./claude
check "相対パスで起動した自分自身（symlink）も飛ばす" "$(exp path2 unset '' 0)" "$T/self" "" PATH="$T/self:$T/bin2:/usr/bin:/bin" --
CMD="$WRAP"

fake_claude "$H/.local/bin/claude" real
check "~/.local/bin/claude と PATH の両方にあれば ~/.local/bin を使う" "$(exp real 1 '' 0)" "$W" "" PATH="$T/bin1:/usr/bin:/bin" --
rm "$H/.local/bin/claude"

ln -s "$WRAP" "$H/.local/bin/claude"
check "~/.local/bin/claude が自分自身なら PATH の claude" "$(exp path1 unset '' 0)" "$H" "" PATH="$T/bin1:/usr/bin:/bin" --
rm "$H/.local/bin/claude"

for p in "" ":" ":-x:rel:" "-x:rel" "." "-tools" "/nonexistent:."; do
  got="$(run "$T/cwdbin" "" PATH="$p" --; echo "err=$(cat "$T/err")")"
  if [[ "$got" == "rc=127"$'\n'"err=orca-claude: claude not found (looked at ~/.local/bin/claude, then PATH)" ]]; then
    ok "空・相対の PATH 要素（PATH='$p'）は見ない（cwd の ./claude を実行しない）"
  else ng "PATH='$p'" "$got"; fi
done

got="$(run "$W" "" PATH=/usr/bin:/bin -- x; echo "err=$(cat "$T/err")")"
if [[ "$got" == "rc=127"$'\n'"err=orca-claude: claude not found (looked at ~/.local/bin/claude, then PATH)" ]]; then
  ok "どこにも claude が無ければ stdout は空で、stderr に書いて 127"
else ng "claude が無い時" "$got"; fi

# --- dash (what /bin/sh is on Debian-like systems)
if [[ -x /bin/dash ]]; then
  RUNNER=/bin/dash
  fake_claude "$H/.local/bin/claude" real
  check "dash でも: 作業場所ではフラグを立てる" "$(exp real 1 '' 0)" "$W" "" --
  check "dash でも: bot の作業場所では立てない" "$(exp real unset '' 0)" "$H/.orca/bots/example-bot" "" --
  rm "$H/.local/bin/claude"
  CMD=./claude
  check "dash でも: 相対パスで起動した自分自身を飛ばす" "$(exp path2 unset '' 0)" "$T/self" "" PATH="$T/self:$T/bin2:/usr/bin:/bin" --
  CMD="$WRAP"; RUNNER=""
fi

echo "passed=$PASS failed=$FAIL"
[[ "$FAIL" -eq 0 ]]
