#!/bin/sh
# Self-check on a throwaway tmux server: hook → state, the unread mark, title fallback, idempotent load, ls order.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
L="pitwall-test-$$"
T="tmux -L $L"
fail=0

eq() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: expected '$3', got '$2'"; fail=1; fi; }

# Never touch the real config or state: not from this script, not from what the test server runs in the background.
XDG_CONFIG_HOME=$(mktemp -d) XDG_STATE_HOME=$(mktemp -d) XDG_DATA_HOME=$(mktemp -d) # data: the installed plugins
export XDG_CONFIG_HOME XDG_STATE_HOME XDG_DATA_HOME XDG_CACHE_HOME="$XDG_DATA_HOME/cache"
export PITWALL_FEATURE_USAGE=on
ISOLATED="$XDG_CONFIG_HOME $XDG_STATE_HOME $XDG_DATA_HOME"
trap '$T kill-server 2>/dev/null; rm -rf $ISOLATED' EXIT
$T -f /dev/null new-session -d -s s -n one -x 120 -y 30
isolate() { $T set-environment -g XDG_CONFIG_HOME "$XDG_CONFIG_HOME" \; set-environment -g XDG_STATE_HOME "$XDG_STATE_HOME" \; set-environment -g XDG_DATA_HOME "$XDG_DATA_HOME"; }
isolate
$T new-window -d -t s -n two
$T set -g window-status-format '#I #W' \; set -g window-status-current-format '#I #W' \; set -g status-right 'R'
SOCK=$($T display -p '#{socket_path}')
unloaded_output=$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ls --workspace s --json 2>"$XDG_STATE_HOME/unloaded")
eq "a workspace on an unloaded server reports failure without JSON" "$? $unloaded_output" '1 '
eq "an unloaded server explains how to load Pitwall" "$(cat "$XDG_STATE_HOME/unloaded")" 'pitwall: not loaded in this tmux server (run pitwall.tmux)'
close_status=0
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ws close s >/dev/null 2>&1 || close_status=$?
eq "workspace close refuses when it cannot inspect the lanes" "$close_status $($T has-session -t '=s' && echo kept)" "1 kept"
$T run-shell "'$ROOT/pitwall.tmux'"
$T run-shell "'$ROOT/pitwall.tmux'" # twice: must not wrap anything twice

P1=$($T display -p -t s:one '#{pane_id}')
P2=$($T display -p -t s:two '#{pane_id}')
hook() { echo "${3:-{\}}" | TMUX="$SOCK,0,0" TMUX_PANE="$1" "$ROOT/bin/pitwall-hook" "$2" "${4:-codex}"; }
state() { $T display -p -t "$1" '#{E:@pitwall-state-fmt}'; }

eq "loaded once into window-status-format" "$($T show -gv window-status-format | grep -o '@pitwall-glyph' | wc -l | tr -d ' ')" 1
eq "tmux's help (prefix ?) lists pitwall's keys: the dashboard, the jump, restore" "$($T list-keys -N | grep -c 'pitwall:')" 3
eq "loaded once into status-right" "$($T show -gv status-right | grep -o '@pitwall-summary' | wc -l | tr -d ' ')" 1

if [ "$($T display -p '#{version}')" = 3.7c ]; then
  # Capture the attached client from outside: capture-pane inside the popup cannot see its frame.
  observer="tmux -L pitwall-observer-$$"
  $T new-session -d -s scrolling 'while :; do echo background-output; sleep 0.03; done'
  $T set -t scrolling status-position top
  $observer -f /dev/null new-session -d -x 100 -y 32 "unset TMUX; exec $T attach -t scrolling"
  for _ in $(seq 1 50); do $T list-clients -t scrolling | grep -q . && break; sleep 0.1; done
  $observer send-keys C-b Space
  for _ in $(seq 1 50); do $observer capture-pane -p | grep -q '│  pitwall' && break; sleep 0.1; done
  stable=yes
  for _ in $(seq 1 15); do
    $observer capture-pane -p | grep -B1 '│  pitwall' | head -1 | grep -q '╭─*╮' || stable=no
    sleep 0.08
  done
  eq "the popup's upper frame survives scrolling behind it with a top status line" "$stable" yes
  $observer kill-server
  $T kill-session -t scrolling
fi

hook "$P2" SessionStart;      eq "SessionStart → idle" "$(state s:two)" idle
hook "$P2" PreToolUse;        eq "PreToolUse → working" "$(state s:two)" working
sleep 0.5
eq "working starts the spinner ticker" "$($T display -p '#{?#{@pitwall_tick_pid},yes,no} #{?#{@pitwall_spin},yes,no}')" "yes yes"
hook "$P2" PermissionRequest; eq "PermissionRequest → asking" "$(state s:two)" asking
i=0
while [ -n "$($T show -gqv @pitwall_tick_pid)" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "ticker stops once nothing works" "$($T display -p '#{?#{@pitwall_tick_pid},running,stopped}')" stopped
hook "$P2" Notification '{"notification_type":"idle_prompt"}'; eq "idle Notification keeps state" "$(state s:two)" asking
hook "$P2" PostToolUse;       eq "PostToolUse → working" "$(state s:two)" working
hook "$P2" Stop '{"background_tasks":[{"id":"a1","type":"subagent","status":"running","description":"a } ] in it"},{"id":"b1","type":"shell","status":"running"}]}'
eq "Stop with a subagent still running → still working" "$(state s:two)" working
hook "$P2" Stop '{"background_tasks":[{"id":"b1","type":"shell","status":"running","command":"pnpm dev"}]}'
eq "a background shell alone does not keep it working" "$(state s:two)" done

REC=$($T new-window -d -P -F '#{pane_id}' -t s: -n recovery)
recover() {
  printf '%s\n' "$2" | TMUX="$SOCK,0,0" TMUX_PANE="$REC" "$ROOT/bin/pitwall-hook" "$1" claude
}
recover UserPromptSubmit '{"session_id":"recover-old"}'
recover Stop '{"session_id":"recover-old","background_tasks":[{"type":"monitor","status":"running"},{"type":"monitor","status":"running","command":"private-fixture"},{"type":"monitor","status":"completed"}]}'
eq "Stop with a passive monitor clears the tab spinner" "$(state "$REC") $($T display -p -t "$REC" '#{E:@pitwall-glyph-plain}')" "done ✓ "
eq "only running monitors are counted" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 2
recover Stop '{"session_id":"recover-old","background_tasks":null}'
eq "an unavailable task snapshot preserves the last report" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 2
recover Stop '{"session_id":"recover-old", "background_tasks": []}'
eq "an empty snapshot removes monitoring even without a lane state change" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 0
recover Stop '{"session_id":"recover-old","background_tasks":[{"type":"shell","status":"running","command":"gh run watch 123; gh run view 123"},{"type":"shell","status":"running","command":"sleep 10 && gh pr checks 42 --watch"},{"type":"shell","status":"running","command":"gh pr checks 42"},{"type":"shell","status":"running","command":"echo gh run watch"},{"type":"shell","status":"running","command":"gh pr checks --repo \"example --watch\""},{"type":"shell","status":"completed","command":"gh run watch 456"}]}'
eq "only running CI watches count, without keeping the turn working" "$(state "$REC") $($T display -p -t "$REC" '#{@pitwall_monitors}')" 'done 2'
recover Stop '{"session_id":"recover-old","background_tasks":[{"type":"shell","status":"running","description":"  Wait for the external job to finish","command":"./job-status.sh 123"},{"type":"shell","status":"running","description":"Start the dev server","command":"pnpm dev"},{"type":"shell","status":"completed","description":"Wait until the tests finish","command":"./job-status.sh 456"}]}'
eq "a running shell explicitly waiting on an external job is a monitor" \
  "$(state "$REC") $($T display -p -t "$REC" '#{@pitwall_monitors}')" 'done 1'

recover Stop '{"session_id":"recover-old","background_tasks":[{"id":"native-a","type":"monitor","status":"running"},{"id":"shell-a","type":"shell","status":"running","description":"Wait for a job","command":"./job.sh"}]}'
old_deadline=$(($(date +%s) - 1))
$T set -p -t "$REC" @pitwall_monitor_until "$old_deadline"
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" _expire-monitor "$REC" recover-old "$((old_deadline - 1))"
eq "an old monitor timer leaves a newer snapshot alone" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 2
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" _expire-monitor "$REC" recover-old "$old_deadline"
eq "native monitors expire without clearing a live shell wait" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 1
eq "a partial timeout does not count as leaving Monitoring" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" features |
  awk '$1 == "monitor-expired" {expired=$4} $1 == "monitor-exit-expired" {exited=$4} END { print expired,exited }')" '1 0'
recover Stop '{"session_id":"recover-old","background_tasks":[{"id":"native-a","type":"monitor","status":"running"},{"id":"shell-a","type":"shell","status":"running","description":"Wait for a job","command":"./job.sh"}]}'
eq "the same expired native monitor cannot be revived by a stale snapshot" "$($T display -p -t "$REC" '#{@pitwall_monitors}')" 1
recover Stop '{"session_id":"recover-old","background_tasks":[]}'
recover UserPromptSubmit '{"session_id":"recover-old"}'
recover StopFailure '{"session_id":"recover-old","agent_id":"delegate","error":"rate_limit"}'
eq "a delegated error leaves the parent working" "$(state "$REC")" working
recover StopFailure '{"session_id":"recover-old","error":"rate_limit","error_details":"private-fixture"}'
eq "a terminal error clears Working and leaves an unread failure" "$($T display -p -t "$REC" '#{@pitwall_state} #{@pitwall_failed}')" 'done 1'
recover PreToolUse '{"session_id":"recover-old"}'
eq "tool-first activity clears the previous failure" "$($T display -p -t "$REC" '#{@pitwall_state} #{@pitwall_failed}')" 'working 0'
recover Stop '{"session_id":"recover-old","background_tasks":[{"type":"monitor","status":"running"}]}'
mkdir "$XDG_CONFIG_HOME/stop-barrier"
cat >"$XDG_CONFIG_HOME/stop-barrier/tmux" <<'SH'
#!/bin/sh
if [ "$1" = "${STOP_BLOCK_ON:-list-clients}" ] && [ ! -e "$STOP_GATE/ready" ]; then
  : >"$STOP_GATE/ready"
  while [ ! -e "$STOP_GATE/release" ]; do sleep .02; done
fi
exec "$STOP_TMUX" "$@"
SH
chmod +x "$XDG_CONFIG_HOME/stop-barrier/tmux"
STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
  recover Stop '{"session_id":"recover-old","background_tasks":[{"type":"monitor","status":"running"},{"type":"monitor","status":"running"}]}' &
slow_stop=$!
i=0
while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
eq "the older Stop reached its write barrier" "$(test -e "$XDG_CONFIG_HOME/stop-barrier/ready" && echo ready)" ready
recover SessionStart '{"session_id":"recover-new"}'
recover UserPromptSubmit '{"session_id":"recover-new"}'
: >"$XDG_CONFIG_HOME/stop-barrier/release"
wait "$slow_stop"
recover StopFailure '{"session_id":"recover-old","error":"rate_limit"}'
eq "a replacement session ignores old terminal events and monitor writes" "$($T display -p -t "$REC" '#{@pitwall_session} #{@pitwall_state} #{?#{@pitwall_monitors},watching,quiet} #{?#{@pitwall_failed},failed,ok}')" 'recover-new working quiet ok'
recover SessionEnd '{"session_id":"recover-new","reason":"clear"}'
recover SessionStart '{"session_id":"recover-old"}'
# A new prompt can arrive during an idle hint or failure without changing the
# Working label or the second stored in @pitwall_since.
for delayed in Notification StopFailure PermissionRequest; do
  recover UserPromptSubmit '{"session_id":"recover-old"}'
  rm -f "$XDG_CONFIG_HOME/stop-barrier/ready" "$XDG_CONFIG_HOME/stop-barrier/release"
  STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
    recover "$delayed" '{"session_id":"recover-old","notification_type":"idle_prompt"}' &
  slow_end=$!
  i=0
  while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
  eq "$delayed reached the old turn's write barrier" "$(test -e "$XDG_CONFIG_HOME/stop-barrier/ready" && echo ready)" ready
  recover UserPromptSubmit '{"session_id":"recover-old"}'
  : >"$XDG_CONFIG_HOME/stop-barrier/release"
  wait "$slow_end"
  eq "a delayed $delayed cannot replace a new working turn" "$(state "$REC")" working
done

recover PermissionRequest '{"session_id":"recover-old"}'
rm -f "$XDG_CONFIG_HOME/stop-barrier/ready" "$XDG_CONFIG_HOME/stop-barrier/release"
STOP_BLOCK_ON=if-shell STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
  recover PermissionRequest '{"session_id":"recover-old"}' &
slow_ask=$!
i=0
while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
eq "a replacement permission reached its write barrier" "$(test -e "$XDG_CONFIG_HOME/stop-barrier/ready" && echo ready)" ready
recover PermissionRequest '{"session_id":"recover-old"}'
latest=$($T show -pv -t "$REC" @pitwall_request)
: >"$XDG_CONFIG_HOME/stop-barrier/release"
wait "$slow_ask"
eq "a delayed permission cannot replace the latest request" "$($T show -pv -t "$REC" @pitwall_request)" "$latest"

recover UserPromptSubmit '{"session_id":"recover-old"}'
recover Stop '{"session_id":"recover-old", "background_tasks": [ {"type":"subagent","status":"running"} ]}'
eq "a running subagent keeps its tab working with formatted JSON" "$(state "$REC")" working
recover Notification '{"session_id":"recover-old","notification_type":"idle_prompt"}'
eq "Claude idle does not acknowledge the parent while a subagent is still working" "$(state "$REC")" working
recover Stop '{"session_id":"recover-old","background_tasks":null}'
eq "a missing snapshot keeps the last reported subagent working" "$(state "$REC")" working
recover SubagentStop '{"session_id":"recover-old","agent_id":"first","background_tasks":[{"id":"second","type":"subagent","status":"running"}]}'
eq "one subagent finishing keeps another subagent working" "$(state "$REC")" working
recover SubagentStop '{"session_id":"recover-old","agent_id":"second","background_tasks":[{"id":"second","type":"subagent","status":"running"},{"id":"watcher","type":"monitor","status":"running"}]}'
eq "the last subagent finishes and leaves the watcher and unread result" "$(state "$REC") $($T display -p -t "$REC" '#{@pitwall_monitors}')" 'done 1'
recover UserPromptSubmit '{"session_id":"recover-old"}'
recover Stop '{"session_id":"recover-old","background_tasks":[{"id":"a","type":"subagent","status":"running"},{"id":"b","type":"subagent","status":"running"}]}'
rm -f "$XDG_CONFIG_HOME/stop-barrier/ready" "$XDG_CONFIG_HOME/stop-barrier/release"
STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
  recover SubagentStop '{"session_id":"recover-old","agent_id":"b","background_tasks":[]}' &
slow_stop=$!
i=0
while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
recover SubagentStop '{"session_id":"recover-old","agent_id":"a","background_tasks":[{"id":"b","type":"subagent","status":"running"}]}'
: >"$XDG_CONFIG_HOME/stop-barrier/release"
wait "$slow_stop"
eq "a final delegate snapshot survives an overlapping intermediate reduction" \
  "$($T display -p -t "$REC" '#{@pitwall_state} #{@pitwall_delegated}')" 'done 0'

recover UserPromptSubmit '{"session_id":"recover-old"}'
rm -f "$XDG_CONFIG_HOME/stop-barrier/ready" "$XDG_CONFIG_HOME/stop-barrier/release"
STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
  recover Stop '{"session_id":"recover-old","background_tasks":[{"id":"fast","type":"subagent","status":"running"}]}' &
slow_stop=$!
i=0
while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
recover SubagentStop '{"session_id":"recover-old","agent_id":"fast","background_tasks":[]}'
: >"$XDG_CONFIG_HOME/stop-barrier/release"
wait "$slow_stop"
eq "a parent Stop cannot revive a child that already stopped" "$(state "$REC")" done

recover UserPromptSubmit '{"session_id":"recover-old"}'
recover Stop '{"session_id":"recover-old","background_tasks":[{"id":"a","type":"subagent","status":"running"},{"id":"b","type":"subagent","status":"running"}]}'
rm -f "$XDG_CONFIG_HOME/stop-barrier/ready" "$XDG_CONFIG_HOME/stop-barrier/release"
STOP_BLOCK_ON=if-shell STOP_TMUX=$(command -v tmux) STOP_GATE="$XDG_CONFIG_HOME/stop-barrier" PATH="$XDG_CONFIG_HOME/stop-barrier:$PATH" \
  recover SubagentStop '{"session_id":"recover-old","agent_id":"b","background_tasks":[{"id":"a","type":"subagent","status":"running"}]}' &
slow_stop=$!
i=0
while [ ! -e "$XDG_CONFIG_HOME/stop-barrier/ready" ] && [ "$i" -lt 100 ]; do sleep .02; i=$((i + 1)); done
recover SubagentStop '{"session_id":"recover-old","agent_id":"a","background_tasks":[{"id":"b","type":"subagent","status":"running"}]}'
: >"$XDG_CONFIG_HOME/stop-barrier/release"
wait "$slow_stop"
eq "simultaneous children cannot keep each other working" \
  "$($T display -p -t "$REC" '#{@pitwall_state} #{@pitwall_delegated}')" 'done 0'

recover UserPromptSubmit '{"session_id":"recover-old"}'
recover SubagentStop '{"session_id":"recover-old","agent_id":"second","background_tasks":[]}'
eq "a late subagent finish does not settle a new foreground turn" "$(state "$REC")" working
recover Notification '{"session_id":"other-session","notification_type":"idle_prompt"}'
eq "another session cannot clear the spinner" "$(state "$REC")" working
recover Notification '{"session_id":"recover-old","notification_type":"idle_prompt"}'
eq "confirmed idle recovers a stuck working tab" "$(state "$REC") $($T display -p -t "$REC" '#{E:@pitwall-glyph-plain}')" "done ✓ "
recover PermissionRequest '{"session_id":"recover-old"}'
recover Notification '{"session_id":"recover-old","notification_type":"idle_prompt"}'
eq "an idle notification leaves a pending permission alone" "$(state "$REC")" asking
recover SessionEnd '{"session_id":"recover-old","reason":"prompt_input_exit"}'
$T kill-pane -t "$REC"

hook "$P2" PostToolUse
hook "$P2" Stop '{"background_tasks":[]}'; eq "Stop away from the lane → done" "$(state s:two)" done
eq "harness recorded" "$($T display -p -t s:two '#{@pitwall_harness}')" codex

out=$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ls | head -1)
case $out in "@1  s/two "*done*) eq "ls puts done first" ok ok ;; *) eq "ls puts done first" "$out" "@1  s/two … done" ;; esac
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ls --json | python3 -I -c 'import json,sys; d=json.load(sys.stdin); assert d[0]["state"]=="done", d' &&
  eq "ls --json parses" ok ok || eq "ls --json parses" bad ok

$T select-window -t s:two; sleep 0.3
eq "visiting the lane clears done" "$(state s:two)" idle
# tmux shows a background command's non-zero exit in the pane: seen and the quota refresh must exit 0 on no-ops.
eq "seen on a window with nothing done exits 0" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" seen s:one >/dev/null; echo $?)" 0
quota_state="$XDG_STATE_HOME/quota-test"
mkdir -p "$quota_state/pitwall/ledger"
quota_pitwall() { TMUX="$SOCK,0,0" XDG_STATE_HOME="$quota_state" "$ROOT/bin/pitwall" "$@"; }
$T set -g @pitwall-codexbar /usr/bin/true
eq "a quota refresh with nothing to show exits 0" "$(quota_pitwall quota --refresh >/dev/null 2>&1; echo $?)" 0
quota_signal="$quota_state/pitwall/ledger/.island"
eq "an empty quota response leaves Island asleep" "$(test ! -e "$quota_signal" && echo quiet)" quiet
cat >"$XDG_STATE_HOME/codexbar" <<'CODEXBAR'
#!/bin/sh
printf '%s\n' '{"provider":"codex","usage":{"primary":{"usedPercent":81}}}'
CODEXBAR
chmod +x "$XDG_STATE_HOME/codexbar"
$T set -g @pitwall-codexbar "$XDG_STATE_HOME/codexbar"
quota_pitwall quota --refresh
eq "publishing quota data wakes Island without putting data in the ledger marker" \
  "$(test -f "$quota_signal" && test ! -s "$quota_signal" && $T show -gqv @pitwall_quota_data)" codex:5h:81:0:ok
rm -f "$quota_signal"
quota_pitwall settings quota off
eq "disabling quota clears the cache and wakes Island" \
  "$(test -f "$quota_signal" && test -z "$($T show -gqv @pitwall_quota_data)" && echo cleared)" cleared
$T set -gu @pitwall-codexbar \; set -gu @pitwall-quota
rm -f "$XDG_CONFIG_HOME/pitwall/settings/quota"

hook "$P1" Notification '{"notification_type":"permission_prompt"}'; eq "permission Notification → asking" "$(state s:one)" asking
QP=$($T new-window -d -P -F '#{pane_id}' -t s: -n qa "printf '\\n  \$ pnpm release --tag v1\\n\\n  Allow command?  › 1. Yes   2. Yes, always   3. No\\n'; exec sleep 300"); sleep 0.3
hook "$QP" PermissionRequest; sleep 1.2
eq "a lane that asks keeps its question and its answers" "$($T display -p -t "$QP" '#{@pitwall_question}|#{@pitwall_choices}')" "Allow pnpm release --tag v1?|1 Yes · 2 Yes, always · 3 No"
pw() { TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" "$@"; }
request=$($T display -p -t "$QP" '#{@pitwall_request}')
since=$($T display -p -t "$QP" '#{@pitwall_since}')
hook "$QP" Notification '{"notification_type":"permission_prompt"}'
eq "a waiting reminder keeps the request identity" "$($T display -p -t "$QP" '#{@pitwall_request}')" "$request"
eq "a waiting lane exports its request identity" "$(pw ls --json | python3 -I -c 'import json,sys; print(next(x["request"] for x in json.load(sys.stdin) if x["window"]=="qa"))')" "$request"
$T set -p -t "$QP" @pitwall_question preserved
pw _question "$QP" "$since" "$request.0"
eq "a stale request callback cannot replace the current question" "$($T display -p -t "$QP" '#{@pitwall_question}')" preserved
pw _question "$QP" "$since" "$request"
prompt_race="$XDG_CONFIG_HOME/prompt-race"
mkdir -p "$prompt_race"
cat >"$prompt_race/tmux" <<'SH'
#!/bin/sh
case "$1:${6:-}" in
  if-shell:capture-pane*)
    captured=$("$REAL_TMUX" "$@") || exit "$?"
    "$REAL_TMUX" set -p -t "$RACE_PANE" @pitwall_request "$NEXT_REQUEST" \; \
      set -p -t "$RACE_PANE" @pitwall_question 'New question?'
    printf '%s\n' "$captured"
    ;;
  *) exec "$REAL_TMUX" "$@" ;;
esac
SH
chmod +x "$prompt_race/tmux"
(
  export REAL_TMUX="$(command -v tmux)" RACE_PANE="$QP" NEXT_REQUEST="$request.1" PATH="$prompt_race:$PATH"
  pw _question "$QP" "$since" "$request"
)
eq "a request replaced during screen capture keeps its own question" \
  "$($T show -pv -t "$QP" @pitwall_question)" 'New question?'
# Earlier prompt capture jobs may still wake the shared ledger. Measure only these escalations.
escalation_state="$XDG_STATE_HOME/escalation-test"
mkdir -p "$escalation_state/pitwall/ledger"
prompt_signal="$escalation_state/pitwall/ledger/.island"
escalate() { TMUX="$SOCK,0,0" XDG_STATE_HOME="$escalation_state" "$ROOT/bin/pitwall" _escalate "$@"; }
escalate "$QP" "$since" "$request"
eq "a replaced request cannot make a newer request urgent" "$($T show -pqv -t "$QP" @pitwall_urgent)" ''
eq "a stale escalation leaves Island asleep" "$(test ! -e "$prompt_signal" && echo quiet)" quiet
escalate "$QP" "$since" "$request.1"
eq "an urgent request wakes Island without adding data to its marker" \
  "$(test -f "$prompt_signal" && test ! -s "$prompt_signal" && $T show -pv -t "$QP" @pitwall_urgent)" 1
$T set -pu -t "$QP" @pitwall_urgent
$T set -p -t "$QP" @pitwall_request "$request"
pw _question "$QP" "$since" "$request"
QR=$(pw ls | awk '$2 ~ /\/qa$/ { print $1 }')
eq "the hook keeps today's ledger, and stats --today reads it" "$(pw stats --today --plain | awk -F '\t' -v p="$QP" '$1 == p { print ($4 >= 0 ? "ok" : "bad") }')" ok
eq "ls --json carries an asking lane's question and choices, for agents" "$(pw ls --json | python3 -I -c 'import json,sys; l=[x for x in json.load(sys.stdin) if x["window"]=="qa"][0]; print(l["question"], "|", l["choices"])')" "Allow pnpm release --tag v1? | 1 Yes · 2 Yes, always · 3 No"
if command -v nvim >/dev/null; then # the Neovim side reads the same lanes: an asking one shows in its status
  NV=$(TMUX="$SOCK,0,0" PATH="$ROOT/bin:$PATH" nvim --headless --clean --cmd "set rtp^=$ROOT" -c "lua local p = require('pitwall'); p.setup(); vim.wait(3000, function() return p.status() ~= '' end); io.write(p.status() .. ' ' .. vim.fn.exists(':Pitwall'))" -c qa 2>&1 | tail -1)
  eq "in Neovim, :Pitwall exists and the status counts the lanes that ask" "$(printf '%s' "$NV" | grep -c '◆[0-9].* 2')" 1
fi
pw answer "$QR" 1 >/dev/null; sleep 0.3
eq "answer sends one key to a lane that asks" "$($T capture-pane -p -t "$QP" | grep -v '^ *$' | tail -1)" 1
cat >"$prompt_race/tmux" <<'SH'
#!/bin/sh
case "$1:${6:-}" in
  if-shell:send-keys*)
    "$REAL_TMUX" set -p -t "$RACE_PANE" @pitwall_request "$NEXT_REQUEST"
    ;;
esac
exec "$REAL_TMUX" "$@"
SH
eq "CLI answer refuses the replacement request on the same pane"   "$(export REAL_TMUX="$(command -v tmux)" RACE_PANE="$QP" NEXT_REQUEST="$request.2" PATH="$prompt_race:$PATH"; pw answer "$QR" 2 2>&1 | grep -c 'request changed')" 1
eq "a refused answer leaves the visible input alone" "$($T capture-pane -p -t "$QP" | grep -v '^ *$' | tail -1)" 1
WR=$(pw ls | awk '$2 ~ /\/two$/ { print $1 }')
eq "and refuses a lane that does not ask" "$(pw answer "$WR" 1 2>&1 | grep -c 'is not asking')" 1
hook "$QP" PostToolUse
eq "and drops them once it moves on" "$($T display -p -t "$QP" '#{@pitwall_question}')" ""
$T kill-pane -t "$QP"
hook "$P1" SessionEnd; sleep 2.6; eq "SessionEnd, the pane back at its shell → gone" "$(state s:one)" gone

$T set -pu -t "$P1" @pitwall_state \; select-pane -t "$P1" -T '⠙ Working on it | dir'
eq "spinner in the title → working without hooks" "$(state s:one)" working

$T select-pane -t "$P1" -T '[ . ] Action Required | Approve the deploy | dir'
eq "Codex's Action Required title → asking without hooks" "$(state s:one)" asking
eq "and the task keeps only its words" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" _lanes | awk -F '\t' '$4 == "one" { print $8 }')" "Approve the deploy"
$T select-pane -t "$P1" -T 'hermes chat'
eq "Hermes, titled hermes, is a lane without hooks too" "$(state s:one)" idle
$T select-pane -t "$P1" -T '⠙ Working on it | dir'
eq "task loses its spinner and Codex dir" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" _lanes | awk -F '\t' '$4 == "one" { print $8 }')" "Working on it"

$T set -p -t "$P1" @pitwall_state asking \; set -p -t "$P2" @pitwall_state done \; select-window -t s:one
W1=$P1; W2=$P2
eq "next from an asking lane goes to the next one" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" next --dry)" "$W2"
$T set -p -t "$P2" @pitwall_state working
eq "next with only this lane waiting stays put" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" next --dry)" ""
$T select-window -t s:two
eq "next from elsewhere goes to the waiting lane" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" next --dry)" "$W1"

eq "glyph renders for asking" "$($T set -p -t "$P2" @pitwall_state asking \; display -p -t s:two '#{E:@pitwall-glyph-plain}')" "◆ "
hook "$P2" Stop # s:two is now the active window of an unattached session: still done
eq "Stop with no client attached → done" "$(state s:two)" done

# Several agents in one window: each pane is its own lane, the window shows the most urgent.
$T select-window -t s:one
P3=$($T split-window -d -P -F '#{pane_id}' -t s:one)
hook "$P1" PreToolUse
hook "$P3" PermissionRequest
eq "two agents in one window keep their own state" "$($T display -p -t "$P1" '#{E:@pitwall-state-fmt}') $($T display -p -t "$P3" '#{E:@pitwall-state-fmt}')" "working asking"
eq "the window shows its most urgent pane" "$($T display -p -t s:one '#{E:@pitwall-window-fmt}')" asking
eq "ls lists both panes as lanes" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ls | awk '$2 ~ /^s\/one\./ { n++ } END { print n }')" 2
hook "$P3" Stop
eq "visiting a window clears every done pane in it" "$($T select-window -t s:two \; select-window -t s:one; sleep 0.3; $T display -p -t "$P3" '#{@pitwall_state}')" idle

# --- a lane asking for too long becomes urgent, with one delayed check and no polling --------------------------
$T set -g @pitwall-urgent-after 1
hook "$P2" PostToolUse
hook "$P2" PermissionRequest
i=0; while [ -z "$($T display -p -t "$P2" '#{@pitwall_urgent}')" ] && [ $i -lt 40 ]; do sleep 0.1; i=$((i + 1)); done
eq "still asking after the wait → urgent" "$($T display -p -t "$P2" '#{@pitwall_urgent}')" 1
eq "the window's ◆ turns red" "$($T display -p -t s:two '#{E:@pitwall-glyph}' | grep -c 'fg=#fb2c36 bold]◆')" 1
hook "$P2" PostToolUse
eq "moving on clears urgent" "$($T display -p -t "$P2" '#{?#{@pitwall_urgent},set,clear}')" clear
hook "$P2" PermissionRequest
hook "$P2" PostToolUse
sleep 1.6
eq "a lane that moved before the wait is not escalated" "$($T display -p -t "$P2" '#{?#{@pitwall_urgent},set,clear}')" clear
$T set -g @pitwall-urgent-after 0

# --- save and restore, with a throwaway state directory ----------------------------------------------------
LANES="$XDG_STATE_HOME/pitwall/lanes"
pw() { TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" "$@"; }

hook "$P2" UserPromptSubmit '{"session_id":"s-hook","transcript_path":"/tmp/t.jsonl","cwd":"/tmp"}' claude
eq "a new session writes its record" "$(cut -f2,3,4 "$LANES/s-hook" 2>/dev/null | tr '\t' ' ')" "s-hook /tmp s"
eq "and remembers its transcript" "$($T display -p -t "$P2" '#{@pitwall_transcript}')" /tmp/t.jsonl
hook "$P2" SessionEnd '{"session_id":"s-hook","reason":"other"}' claude
eq "an exit by signal keeps the record" "$([ -f "$LANES/s-hook" ] && echo kept)" kept
hook "$P2" SessionEnd '{"session_id":"s-hook","reason":"prompt_input_exit"}' claude
eq "a deliberate exit forgets it" "$([ -f "$LANES/s-hook" ] && echo kept || echo gone)" gone

now=$(date +%s)
server=$($T display -p '#{pid}')
printf 'claude\ts-api\t/tmp\twork\t2\tapi\t1\t1\t%s\n' "$now" >"$LANES/s-api"       # a server that died
printf 'codex\ts-api2\t/tmp\twork\t2\tapi\t2\t1\t%s\n' "$now" >"$LANES/s-api2"      # same window, second pane
printf 'claude\ts-web\t/tmp\twork\t3\tweb\t1\t%s\t%s\n' "$server" "$now" >"$LANES/s-web" # closed on this server
$T set -g @pitwall-resume-claude 'echo resumed {id}' \; set -g @pitwall-resume-codex 'echo resumed {id}' \; set -g default-shell /bin/sh

eq "restore counts the lanes of a dead server" "$(pw restore --count)" 2
pw restore >/dev/null
sleep 0.5
eq "restore rebuilds the window with both agents" "$($T display -p -t '=work:2' '#{window_name} #{window_panes}')" "api 2"
eq "each pane resumes its own session" "$($T list-panes -t '=work:2' -F '#{@pitwall_session}' | sort | tr '\n' ' ')" "s-api s-api2 "
PA=$($T list-panes -t '=work:2' -F '#{pane_id} #{@pitwall_session}' | awk '$2 == "s-api" { print $1 }')
PB=$($T list-panes -t '=work:2' -F '#{pane_id} #{@pitwall_session}' | awk '$2 == "s-api2" { print $1 }')
# The resume command reaches its own pane (typed into a fresh shell, so the line itself is the evidence).
ran() { $T capture-pane -p -J -t "$PA" | grep -qE 'echo resumed s-api[[:space:]]*$' && echo yes || echo no; }
i=0; while [ "$(ran)" != yes ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
eq "the resume command reached its pane" "$(ran)" yes
[ "$(ran)" = yes ] || { echo "      pane $PA shows:"; $T capture-pane -p -J -t "$PA" | sed 's/^/      | /'; }
eq "a lane closed on purpose stays closed" "$($T list-windows -t '=work' -F '#{window_index}' | grep -c '^3$')" 0
eq "restoring twice opens nothing new" "$(pw restore --count)" 0
eq "dispatch reserves the lanes without rewriting the recovery record" \
  "$(pw saved | awk '$1 == "starting" { n++ } END { print n+0 }') $(cut -f8 "$LANES/s-api") $(cut -f8 "$LANES/s-api2")" '2 1 1'
hook "$PA" SessionStart '{"session_id":"s-api","cwd":"/tmp"}' claude
eq "a matching SessionStart promotes only that lane and updates its record" \
  "$($T display -p -t "$PA" '#{?#{@pitwall_resume_pending},pending,ready}') $(cut -f8 "$LANES/s-api") $(cut -f8 "$LANES/s-api2")" "ready $server 1"
$T set -p -t "$PB" @pitwall_resume_pending "codex:$now"
pw _restore-timeout "$PB" s-api2 "codex:$now"
pw _restore-timeout "$PB" s-api2 "codex:$now"
eq "timeout leaves the unconfirmed shell open and makes the old record retryable" \
  "$($T display -p -t "$PB" '#{?#{@pitwall_session},reserved,free}') $(pw restore --count) $(cut -f8 "$LANES/s-api2")" 'free 1 1'
eq "a repeated timeout counts only once" "$(pw features | awk '$1 == "restore-unconfirmed" { print $4 }')" 1
eq "saved distinguishes running, retryable and deliberately closed lanes" \
  "$(pw saved | awk '{ print $1 }' | sort | uniq -c | awk '{ printf "%s=%s ", $2, $1 }')" "closed=1 restorable=1 running=1 "
i=0
while [ "$(pw features | awk '$1 == "restore-confirmed" {print $4}')" = 0 ] && [ "$i" -lt 20 ]; do
  sleep .1; i=$((i + 1))
done
eq "only the restore with a matching pending SessionStart is confirmed" "$(pw features | awk '$1 == "restore-confirmed" { print $4 }')" 1
eq "single restore cannot reopen a lane closed on this server" "$(pw restore --one s-web 2>&1)" "pitwall: this lane is no longer recoverable"
printf 'grok\ts-grok\t/tmp\tgone\t1\tg\t1\t1\t%s\n' "$now" >"$LANES/s-grok"
printf 'mystery\ts-myst\t/tmp\tgone\t1\tg\t2\t1\t%s\n' "$now" >"$LANES/s-myst"
eq "restore knows how grok resumes" "$(pw restore --dry | grep -c '(grok)')" 1
eq "an agent it does not know waits for @pitwall-resume-<agent>" "$(pw restore --dry | grep -c 'unknown agent mystery')$($T set -g @pitwall-resume-mystery 'mystery --again {id}'; pw restore --dry | grep -c '(mystery)')" 11
rm -f "$LANES/s-grok" "$LANES/s-myst"

RECOVERY_TEST=$(mktemp -d)
ISOLATED="$ISOLATED $RECOVERY_TEST"
recovery() { TMUX="$SOCK,0,0" XDG_STATE_HOME="$RECOVERY_TEST/state" CLAUDE_CONFIG_DIR="$RECOVERY_TEST/claude" CODEX_HOME="$RECOVERY_TEST/codex" HERMES_HOME="$RECOVERY_TEST/hermes" "$ROOT/bin/pitwall" "$@"; }
pool="$RECOVERY_TEST/state/pitwall/lanes"
mkdir -p "$pool" "$RECOVERY_TEST/claude/projects/profile" "$RECOVERY_TEST/codex/sessions/2026/01/01" "$RECOVERY_TEST/codex/archived_sessions" "$RECOVERY_TEST/hermes"
missing=00000000-0000-7000-8000-000000000001
present=00000000-0000-7000-8000-000000000002
missing_codex=00000000-0000-7000-8000-000000000003
present_codex=00000000-0000-7000-8000-000000000004
: >"$RECOVERY_TEST/claude/projects/profile/$present.jsonl"
: >"$RECOVERY_TEST/codex/archived_sessions/rollout-$present_codex.jsonl"
printf 'claude\t%s\t/tmp\tfixture\t1\tmissing\t0\t1\t%s\n' "$missing" "$now" >"$pool/$missing"
printf 'claude\t%s\t/tmp\tfixture\t2\tpresent\t0\t1\t%s\n' "$present" "$now" >"$pool/$present"
printf 'codex\t%s\t/tmp\tfixture\t3\tmissing\t0\t1\t%s\n' "$missing_codex" "$now" >"$pool/$missing_codex"
printf 'codex\t%s\t/tmp\tfixture\t4\tpresent\t0\t1\t%s\n' "$present_codex" "$now" >"$pool/$present_codex"
printf 'grok\tmissing-folder\t%s\tfixture\t5\tmissing-folder\t0\t1\t%s\n' "$RECOVERY_TEST/deleted" "$now" >"$pool/missing-folder"
eq "restore accepts available Claude and archived Codex sessions, and hides deleted sessions and folders" \
  "$(recovery restore --list | cut -f2 | paste -sd ' ' -)" "$present $present_codex"
superseded=00000000-0000-7000-8000-000000000005
: >"$RECOVERY_TEST/claude/projects/profile/$superseded.jsonl"
printf 'claude\t%s\t/tmp\tfixture\t1\tsuperseded\t0\t1\t%s\n' "$superseded" "$((now - 10))" >"$pool/$superseded"
eq "a deleted latest session does not revive an older session from the same slot" \
  "$(recovery restore --list | cut -f2 | paste -sd ' ' -)" "$present $present_codex"
eq "a deleted Claude session cannot be restored by id" \
  "$(recovery restore --one "$missing" 2>&1)" 'pitwall: this lane is no longer recoverable'
eq "the rejected restore counts only an event identifier" \
  "$(recovery features | awk '$1 == "restore-unavailable" { print $4 }')" 1

checkpoint_pane=$($T new-window -dP -t s: -F '#{pane_id}' -n checkpoint-layout 'exec sleep 300')
$T set -p -t "$checkpoint_pane" @pitwall_state idle \; set -p -t "$checkpoint_pane" @pitwall_session never-prune-live \; set -p -t "$checkpoint_pane" @pitwall_harness claude
old=$((now - 31 * 86400))
printf 'claude\tnever-prune-live\t/tmp\tfixture\t6\told-layout\t0\t1\t%s\n' "$old" >"$pool/never-prune-live"
printf 'claude\told-recovery\t/tmp\tfixture\t7\told-recovery\t0\t1\t%s\n' "$old" >"$pool/old-recovery"
$T set -g @pitwall-restore-retention-days 0
recovery _restore-checkpoint
eq "retention zero keeps an inactive record" "$([ -f "$pool/old-recovery" ] && echo kept)" kept
$T set -g @pitwall-restore-retention-days 30
recovery _restore-checkpoint
eq "checkpoint updates the active lane and removes only the expired record" \
  "$(cut -f6 "$pool/never-prune-live") $([ ! -e "$pool/old-recovery" ] && echo expired) $([ -f "$RECOVERY_TEST/claude/projects/profile/$present.jsonl" ] && echo transcript-kept)" \
  'checkpoint-layout expired transcript-kept'
eq "checkpoint reports autosave and expiry through local feature counts" \
  "$(recovery features | awk '$1 == "restore-autosave" && $4 > 0 {s=1} $1 == "restore-expired" {p=$4} END { print s,p }')" '1 1'
$T set -gu @pitwall-restore-retention-days
$T kill-window -t "$checkpoint_pane"

if ! python3 "$ROOT/test/panels.py"; then fail=1; fi
python3 -I "$ROOT/test/bookmarks.py" || fail=1
python3 -I "$ROOT/test/mobile.py" || fail=1
python3 -I "$ROOT/test/dashboard-fetch.py" || fail=1
python3 -I "$ROOT/test/sessions.py" || fail=1
if command -v cargo >/dev/null 2>&1; then
  cargo test --locked --manifest-path "$ROOT/runtime/core/Cargo.toml" &&
    cargo test --locked --manifest-path "$ROOT/runtime/pty/Cargo.toml" &&
    cargo build --locked --manifest-path "$ROOT/runtime/pty/Cargo.toml" --bins --example shadow --example tmux --target-dir "$ROOT/runtime/pty/target" &&
    python3 -I "$ROOT/test/shadow.py" "$ROOT/runtime/pty/target/debug/examples/shadow" &&
    python3 -I "$ROOT/test/pty.py" "$ROOT/runtime/pty/target/debug/pitwall-pty" || fail=1
fi
if command -v node >/dev/null 2>&1 && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 22 ]; then
  node "$ROOT/mobile/sync-design.mjs" --check || fail=1
  node --test "$ROOT/test/iphone-workspace.mjs" "$ROOT/test/mobile-design.mjs" "$ROOT/test/mobile-drafts.mjs" "$ROOT/test/mobile-receipts.mjs" || fail=1
fi

# Feature use is independent of lanes and reports both time windows and unobserved features.
FEATURE_TEST=$(mktemp -d); ISOLATED="$ISOLATED $FEATURE_TEST"
feature_test() { XDG_STATE_HOME="$FEATURE_TEST" "$ROOT/bin/pitwall" "$@"; }
eq "a fresh feature report includes unused actions" "$(feature_test features | awk '$1 == "usage" { print $2, $3, $4 }')" "0 0 0"
(
  XDG_STATE_HOME=$FEATURE_TEST
  . "$ROOT/lib/pitwall-features.sh"
  feature_use usage
  today=$(($(date -u +%s) / 86400))
  for age in 6 7 29 30; do printf 'usage\n' >"$FEATURE_DIR/$((today - age)).log"; done
  PITWALL_FEATURE_USAGE=off feature_use usage
  feature_use inbox
  feature_use 'unexpected private text'
  feature_use Bad view
)
eq "feature time windows use UTC calendar days and opt-out stops new events" \
  "$(feature_test features | awk '$1 == "usage" { print $2, $3, $4 }')" "2 4 5"
eq "feature logs only store the known action IDs" \
  "$(sort -u "$FEATURE_TEST/pitwall/features/"*.log)" usage
printf '%s\n' inbox >>"$FEATURE_TEST/pitwall/features/$(($(date -u +%s) / 86400)).log"
eq "the report still reads historical Inbox use" "$(feature_test features | awk '$1 == "inbox" { print $2, $3, $4 }')" "1 1 1"
printf '%s\n' 'not a feature' >>"$FEATURE_TEST/pitwall/features/$(($(date -u +%s) / 86400)).log"
eq "the report ignores malformed feature records" "$(feature_test features | grep -c 'not a feature')" 0

# --- usage limits, from a synthetic CodexBar payload -------------------------------------------------------
quota() { printf '%s' "$1" | "$ROOT/bin/pitwall-quota" 1800000000 | sed -n 2p; }
eq "limits read as session and week" \
  "$(quota '[{"provider":"claude","usage":{"primary":{"usedPercent":7},"secondary":{"usedPercent":34}}}]')" "claude 5h 7% · wk 34%"
eq "each window shows the time to its reset" \
  "$(quota '[{"provider":"codex","usage":{"primary":{"usedPercent":12,"resetsAt":"2027-01-15T09:30:00Z"},"secondary":{"usedPercent":91,"resetsAt":"2027-01-18T08:00:00Z"}}}]')" "codex 5h 12% ↻1h · wk 91% ↻3d"
eq "a week on course to run out turns amber" \
  "$(printf '%s' '[{"provider":"claude","usage":{"secondary":{"usedPercent":40}},"pace":{"secondary":{"willLastToReset":false}}}]' | "$ROOT/bin/pitwall-quota" 1800000000 | head -1 | grep -Fc '#{E:@pitwall-tone-warn}]40%')" 1
eq "no data, no segment" "$(quota '[]')" ""
eq "a reset in the past is due, without a new countdown" \
  "$(quota '[{"provider":"codex","usage":{"primary":{"usedPercent":42,"resetsAt":"2027-01-15T07:59:59Z"}}}]')" "codex 5h 42% ↻due"

# --- OpenTimeline signals, against an address nothing listens on --------------------------------------------
XDG_STATE_HOME=$(mktemp -d) XDG_CONFIG_HOME=$(mktemp -d)
export XDG_STATE_HOME XDG_CONFIG_HOME
ISOLATED="$ISOLATED $XDG_CONFIG_HOME $XDG_STATE_HOME"
isolate
PENDING="$XDG_STATE_HOME/pitwall/signals.jsonl"
OT="$ROOT/plugins/opentimeline/bin/opentimeline"
eq "no plugins yet: pitwall ot is not a command" "$(pw ot status 2>&1 | grep -c 'unknown command ot')" 1
eq "the OpenTimeline plugin installs by name, linked from the checkout" "$(pw plugin add opentimeline | grep -c 'opentimeline 0.1.0 installed: the OpenTimeline view, pitwall ot, on lane.state, lane.urgent') $(readlink "$XDG_DATA_HOME/pitwall/plugins/opentimeline")" "1 $ROOT/plugins/opentimeline"
eq "and lists itself" "$(pw plugin ls | grep -c '^opentimeline  *0.1.0  *official')" 1
TMUX="$SOCK,0,0" PITWALL="$ROOT/bin/pitwall" "$OT" hook lane.state "$P2" working asking
eq "not connected, nothing is sent or kept" "$([ -f "$PENDING" ] && echo kept || echo none)" none
echo t >"$XDG_CONFIG_HOME/token"
pw ot connect "$XDG_CONFIG_HOME/token" --url http://127.0.0.1:9 >/dev/null
eq "pitwall ot is the plugin's command" "$(sed -n 1p "$XDG_CONFIG_HOME/pitwall/opentimeline")" "http://127.0.0.1:9"
TMUX="$SOCK,0,0" PITWALL="$ROOT/bin/pitwall" "$OT" hook lane.state "$P2" working asking
eq "an unreachable Timeline keeps the signal" "$(wc -l <"$PENDING" | tr -d ' ')" 1
eq "asking needs attention" "$(python3 -I -c 'import json,sys; s=json.loads(open(sys.argv[1]).readline()); print(s["kind"], s["attention"], s["subject"])' "$PENDING")" "lane.state attention lane:s/two"
$T set -p -t "$P2" @pitwall_state asking
hook "$P2" PostToolUse # leaving asking: the hook sends the change in the background
i=0; while [ "$(wc -l <"$PENDING" | tr -d ' ')" != 2 ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
eq "leaving asking is reported too, with attention none" "$(tail -1 "$PENDING" | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print(s["state"], s["attention"])')" "working none"
TMUX="$SOCK,0,0" PITWALL="$ROOT/bin/pitwall" "$OT" hook lane.urgent "$P2" 10
eq "an escalation is sent as urgent" "$(tail -1 "$PENDING" | python3 -I -c 'import json,sys; s=json.load(sys.stdin); print(s["state"], s["attention"], s["summary"])')" "asking urgent s/two: still asking after 10m"
$T set -g @pitwall_seg_opentimeline 3
eq "Needs you's count, the plugin's piece, shows in the status line" "$($T display -p -t s:two '#{E:@pitwall-summary}' | grep -c '⚑ 3')" 1
$T set -gu @pitwall_seg_opentimeline

# --- plugins: from a folder and from a git repo; a view, an action, a command, a hook, a piece of the status line -----
PLUG=$(mktemp -d "$ROOT/.fake.XXXXXX"); ISOLATED="$ISOLATED $PLUG" # not /tmp: CI mounts it noexec
mkdir -p "$PLUG/demo/bin"
cat >"$PLUG/demo/plugin.toml" <<'EOF'
name = "demo"
version = "1.0.0"
pitwall = ">=0.1"
run = "bin/demo"
events = "lane.state"
view = "Demo"
command = "tune"
segment = "♪"
segment_color = "muted"
EOF
cat >"$PLUG/demo/bin/demo" <<'EOF'
#!/bin/sh
here=$(cd "$(dirname "$0")/.." && pwd)
case $1 in
  hook) shift; echo "$*" >>"$here/events" ;;
  view)
    if [ -n "${PITWALL_VIEW_PREVIEW:-}" ] && [ -f "$here/loading" ]; then
      printf 'head\tCOLLECTIONS\tspotlight\nrow\tc1\t♫\tOld road music\t\troad music\n' >"$PITWALL_VIEW_PREVIEW.tmp"
      mv "$PITWALL_VIEW_PREVIEW.tmp" "$PITWALL_VIEW_PREVIEW"
    fi
    while [ -f "$here/first-page" ]; do sleep 0.1; done
    if [ -n "${PITWALL_VIEW_PREVIEW:-}" ] && [ -f "$here/loading" ]; then
      printf 'head\tCOLLECTIONS\tspotlight\nrow\tc1\t♫\tMore road music\t\troad music\n' >"$PITWALL_VIEW_PREVIEW.tmp"
      mv "$PITWALL_VIEW_PREVIEW.tmp" "$PITWALL_VIEW_PREVIEW"
    fi
    while [ -f "$here/loading" ]; do sleep 0.1; done
    if [ "${2-}" = collection ]; then
      printf 'head\tINSIDE COLLECTION\nrow\ti1\t·\tFirst item\t\tfirst item\nrow\ti2\t·\tSecond item\t\tsecond item\nact\ti2\tplay\t⏎\tPlay item\t\trun\n'
      exit
    fi
    printf 'pin\tt1\tk:⏎\n'
    printf 'unit\ttrack\ttracks\nbadge\t{green}♪\nright\tdemo totals\nhead\tQUEUE\tcount timeline\nrow\tt1\t{green}▶\tFirst song alpha\t{dim}3:12\tfirst song\talpha\t0\nrow\tt2\t{muted}·\tSecond song\t{dim}4:01\tsecond song\t\t0\nact\tt1\tplay\t⏎\tPlay it\tStarts the track.\trun\nact\tt1\tcopy\ty\tCopy the title\tInto the clipboard.\tcopy\tFirst song alpha\nside\tt1\t{dim}\t{green}NOW{/} PLAYING\nside\tt1\t{bold}{text}\tFirst song alpha\n'
    printf 'head\tCOLLECTIONS\tspotlight\nrow\tc1\t♫\tRoad music\t\troad music\nact\tc1\tbrowse\t⏎\tBrowse collection\t\tpage\tcollection\n' ;;
  act)
    while [ -f "$here/action-wait" ]; do sleep 0.1; done
    echo "$2 $3" >>"$here/acts"
    printf 'notice\tplaying %s\n' "$3"
    [ "$3" != i2 ] || printf 'refresh\troot\n'
    ;;
  cmd) shift; echo "tune: $*" ;;
esac
EOF
chmod +x "$PLUG/demo/bin/demo"
eq "a local folder installs as a link" "$(pw plugin add "$PLUG/demo" | grep -c 'demo 1.0.0 installed') $(readlink "$XDG_DATA_HOME/pitwall/plugins/demo")" "1 $PLUG/demo"
eq "its command is pitwall's, and the help lists it" "$(pw tune up) $(pw --help | grep -c 'pitwall tune …  *from the demo plugin')" "tune: up 1"
eq "the report counts the plugin command and lists the unopened view at zero" \
  "$(pw features | awk '$1 == "plugin.demo.command" || $1 == "plugin.demo.view" { print $1, $4 }')" \
  "$(printf '%s\n' 'plugin.demo.command 1' 'plugin.demo.view 0')"
$T set -p -t "$P2" @pitwall_state working \; set -p -t "$P2" @pitwall_session plugin-test
hook "$P2" PermissionRequest
hook "$P2" PermissionRequest '{"session_id":"foreign"}' claude
eq "an unbound or foreign permission cannot take a bound pane" "$(state "$P2")" working
hook "$P2" PermissionRequest '{"session_id":"plugin-test"}' claude
i=0; while ! grep -q asking "$PLUG/demo/events" 2>/dev/null && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
eq "a lane's state change reaches the plugins that listen" "$(cat "$PLUG/demo/events" 2>/dev/null)" "lane.state $P2 working asking"
$T set -g @pitwall_seg_demo 7
eq "and its piece of the status line shows while it holds something" "$($T display -p -t s:two '#{E:@pitwall-summary}' | grep -c '♪ 7')" 1
$T set -g @pitwall_seg_demo 0
eq "and hides at 0" "$($T display -p -t s:two '#{E:@pitwall-summary}' | grep -c '♪')" 0
printf 'segment_where = "rule"\n' >>"$PLUG/demo/plugin.toml"
$T set -g @pitwall-layout tabs; pw plugin _index
eq "a piece that asks for the rule goes there in the tabs layout" "$($T show -gv @pitwall-rule-segments | grep -c '@pitwall_seg_demo') $($T show -gv @pitwall-segments | grep -c '@pitwall_seg_demo')" "1 0"
$T set -gu @pitwall-layout; pw plugin _index
eq "and at the top in the inline layout, which has no rule" "$($T show -gv @pitwall-segments | grep -c '@pitwall_seg_demo')" 1
bad() { # bad <key> <value> <what the refusal says>: a copy of demo with one key changed is refused
  rm -rf "$PLUG/bad"; cp -R "$PLUG/demo" "$PLUG/bad"
  sed -i.bak "s|^$1 = .*|$1 = \"$2\"|" "$PLUG/bad/plugin.toml"; sed -i.bak 's|^name = .*|name = "bad"|' "$PLUG/bad/plugin.toml"
  [ "$1" = name ] && sed -i.bak "s|^name = .*|name = \"$2\"|" "$PLUG/bad/plugin.toml"
  pw plugin add "$PLUG/bad" 2>&1 | grep -c "$3"
}
eq "refused: a name that is not lowercase" "$(bad name Bad 'lowercase letters')" 1
eq "refused: a run outside the plugin" "$(bad run ../x 'inside the plugin')" 1
eq "refused: an event pitwall does not send" "$(bad events lane.nope 'no event called lane.nope')" 1
eq "refused: a command pitwall has" "$(bad command ls "pitwall ls is pitwall's own")" 1
for builtin in agents bookmark desktop island sessions; do
  eq "refused: a plugin claiming $builtin" "$(bad command "$builtin" "pitwall $builtin is pitwall's own")" 1
done
eq "refused: a newer pitwall than this one" "$(bad pitwall '>=99.0' 'needs pitwall >=99.0')" 1
eq "refused: a segment somewhere pitwall does not draw" "$(bad segment_where sky 'segment_where is status or rule')" 1
eq "none of them was installed" "$(ls "$XDG_DATA_HOME/pitwall/plugins" | tr '\n' ' ')" "demo opentimeline "
REPO="$PLUG/repo"; cp -R "$PLUG/demo" "$REPO"
sed -i.bak 's|^name = .*|name = "gitdemo"|; s|^command = .*|command = "gtune"|; s|^view = .*||' "$REPO/plugin.toml"; rm -f "$REPO/plugin.toml.bak"
G="git -C $REPO -c user.email=t@t -c user.name=t"
$G init -q && $G add -A && $G commit -qm one
eq "a repo is shown first and installed only after a yes" "$(pw plugin add "file://$REPO" </dev/null 2>&1 | grep -c 'runs bin/demo with: pitwall gtune, on lane.state, ♪ in the status line') $(pw plugin add "file://$REPO" </dev/null 2>&1 | grep -c 'not installed') $([ -e "$XDG_DATA_HOME/pitwall/plugins/gitdemo" ] && echo there || echo absent)" "1 1 absent"
eq "with --yes it is cloned" "$(pw plugin add "file://$REPO" --yes | grep -c 'gitdemo installed') $(pw plugin ls | grep -A0 '^gitdemo' | grep -c "file://$REPO@")" "1 1"
sed -i.bak 's|^version = .*|version = "1.1.0"|' "$REPO/plugin.toml"; rm -f "$REPO/plugin.toml.bak"; $G commit -qam two
eq "update takes the repo's new commits after a yes" "$(pw plugin update gitdemo --yes | grep -c 'gitdemo: now at') $(pw plugin ls | grep '^gitdemo' | awk '{ print $2 }')" "1 1.1.0"
eq "doctor checks every plugin" "$(pw doctor | grep -c '^ok    plugin ')" 3
eq "rm deletes a clone, and only unlinks a folder" "$(pw plugin rm gitdemo; pw plugin rm demo; ls "$XDG_DATA_HOME/pitwall/plugins" | tr '\n' ' ')$([ -x "$PLUG/demo/bin/demo" ] && echo kept)" "pitwall: gitdemo removed
pitwall: demo removed
opentimeline kept"
eq "and its command goes with it" "$(pw tune x 2>&1 | grep -c 'unknown command tune')" 1
pw plugin add "$PLUG/demo" >/dev/null # the dashboard below shows its view

# --- workspaces: a lane moves to another session and keeps running ---------------------------------------------
eq "workspaces list each session with its lanes" "$(pw ws | grep -c ' s ')" 1
$T set -p -t "$P2" @pitwall_state asking \; set -p -t "$P2" @pitwall_session s-move
mkdir -p "$XDG_STATE_HOME/pitwall/lanes"
printf 'claude\ts-move\t/tmp\ts\t2\ttwo\t0\t%s\t%s\n' "$($T display -p '#{pid}')" "$(date +%s)" >"$XDG_STATE_HOME/pitwall/lanes/s-move"
pw move two lab >/dev/null
eq "the window moved to a new workspace" "$($T display -p -t "$P2" '#{session_name}:#{window_name}')" "lab:two"
eq "the new workspace holds only the moved window" "$($T list-windows -t '=lab' | wc -l | tr -d ' ')" 1
eq "its agent kept running, with its state" "$($T display -p -t "$P2" '#{@pitwall_state}')" asking
eq "its restore record follows it" "$(cut -f4 "$XDG_STATE_HOME/pitwall/lanes/s-move")" lab
eq "another workspace that needs you shows in the status line" "$($T display -p -t s:one '#{E:@pitwall-summary}' | grep -c '◆ lab')" 1
eq "a workspace with agents is not closed by accident" "$(pw ws close lab 2>/dev/null; $T has-session -t '=lab' && echo kept)" kept
pw ws rename lab oss >/dev/null
eq "renaming a workspace keeps its records in step" "$(cut -f4 "$XDG_STATE_HOME/pitwall/lanes/s-move")" oss
pw move "oss:two" s >/dev/null
eq "and the lane can come back" "$($T display -p -t "$P2" '#{session_name}')" s
echo '{"session_id":"s-move"}' | TMUX="$SOCK,0,0" TMUX_PANE='' "$ROOT/bin/pitwall-hook" PreToolUse claude
eq "a hook without TMUX_PANE finds its pane by the session it holds" "$(state s:two)" working
echo '{"session_id":"nobody"}' | TMUX="$SOCK,0,0" TMUX_PANE='' "$ROOT/bin/pitwall-hook" Stop claude
eq "and one whose session no pane holds changes nothing" "$(state s:two)" working

# Codex runs hooks in a shared daemon whose TMUX_PANE names a pane long gone (tmux 3.7 then prints empty fields
# and exits 0). Two Codex in one directory are told apart by the thread name in their title; a lone Claude by
# its directory. Fake agents: copies of sleep named like the real processes.
FAKE=$(mktemp -d "$ROOT/.fake.XXXXXX"); ISOLATED="$ISOLATED $FAKE" # not /tmp: CI mounts it noexec
for a in codex 2.1.327 opencode hermes; do # macOS names a process after its binary, Linux after its argv[0]
  if command -v codesign >/dev/null; then cp /bin/sleep "$FAKE/$a" && codesign -f -s - "$FAKE/$a" 2>/dev/null
  else printf '#!/bin/bash\nexec -a %s python3 -c "import time; time.sleep(int(\\"$1\\"))"\n' "$a" >"$FAKE/$a"; chmod +x "$FAKE/$a"; fi
done; mkdir -p "$FAKE/proj" "$FAKE/home"
printf '{"id":"cx-b","thread_name":"Fix the board"}\n' >"$FAKE/home/session_index.jsonl"
CA=$($T new-window -d -P -F '#{pane_id}' -t s: -n cxa -c "$FAKE/proj" "exec $FAKE/codex 300")
CB=$($T new-window -d -P -F '#{pane_id}' -t s: -n cxb -c "$FAKE/proj" "exec $FAKE/codex 300")
CL=$($T new-window -d -P -F '#{pane_id}' -t s: -n cl -c "$FAKE" "exec $FAKE/2.1.327 300")
$T select-pane -t "$CA" -T 'Ship the docs | proj' \; select-pane -t "$CB" -T 'Fix the board | proj'
sleep 0.3
daemon() { echo "{\"session_id\":\"$1\",\"cwd\":\"$2\"}" | TMUX="$SOCK,0,0" TMUX_PANE=%999 CODEX_HOME="$FAKE/home" "$ROOT/bin/pitwall-hook" "$3" "$4"; }
daemon cx-b "$FAKE/proj" PreToolUse codex
eq "a daemon's stale pane: the Codex lane is found by its thread name" "$($T display -p -t "$CB" '#{@pitwall_state}')" working
[ "$($T display -p -t "$CB" '#{@pitwall_state}')" = working ] || { echo "  FAKE=$FAKE ($(cd "$FAKE/proj" && pwd -P))"; $T list-panes -a -F '  #{pane_id} [#{pane_current_path}] [#{pane_current_command}] [#{pane_title}]'; }
eq "and the other Codex in that directory is left alone" "$($T display -p -t "$CA" '#{@pitwall_state}')" ""
daemon cx-b "$FAKE/proj" Stop codex
eq "once found, its session leads back to it" "$($T display -p -t "$CB" '#{@pitwall_state}')" done
eq "and the record is right, not empty fields" "$(cut -f4,6 "$XDG_STATE_HOME/pitwall/lanes/cx-b")" "s	cxb"
daemon cx-z "$FAKE/proj" PreToolUse codex
eq "two Codex and no thread name to tell them apart: neither is touched" "$($T display -p -t "$CA" '#{@pitwall_state}')" ""
$T set -p -t "$CA" @pitwall_session cx-a
hook "$CA" UserPromptSubmit '{"session_id":"cx-a"}'
hook "$CB" UserPromptSubmit '{"session_id":"cx-b"}'
hook "$CA" Stop '{"session_id":"cx-b"}'
eq "a daemon's live but wrong pane cannot take another Codex session" "$($T display -p -t "$CA" '#{@pitwall_session} #{@pitwall_state}') $($T display -p -t "$CB" '#{@pitwall_session} #{@pitwall_state}')" "cx-a working cx-b done"
hook "$CA" Stop '{"session_id":"unmatched"}'
eq "an unmatched Stop leaves the live pane alone" "$($T display -p -t "$CA" '#{@pitwall_session} #{@pitwall_state}')" "cx-a working"

codex_turn() { hook "$CA" "$1" "{\"session_id\":\"cx-a\",\"turn_id\":\"$2\"}"; }
while read -r event turn expected; do
  codex_turn "$event" "$turn"
  eq "Codex $event on $turn preserves turn ordering" "$(state "$CA")" "$expected"
done <"$ROOT/test/fixtures/codex-turns.txt"
codex_turn UserPromptSubmit first
codex_turn PermissionRequest first
codex_turn Interrupt first
eq "interrupt clears a Codex spinner or pending approval without Stop" "$(state "$CA")" idle
codex_turn PostToolUse first
eq "a late tool result cannot revive an interrupted Codex turn" "$(state "$CA")" idle
codex_turn UserPromptSubmit second
codex_turn UserPromptSubmit third
codex_turn Stop second
codex_turn Interrupt first
eq "old terminal events leave the current Codex turn working" "$(state "$CA")" working
hook "$CA" SessionStart '{"session_id":"cx-a","source":"compact"}'
eq "Codex compaction does not reset the current turn to idle" "$(state "$CA")" working

codex_turn UserPromptSubmit title-turn
CODEX_TTY=$($T display -p -t "$CA" '#{pane_tty}')
codex_title() { printf '\033]2;%s\007' "$1" > "$CODEX_TTY"; }
codex_title '⠙ Ship the docs | proj'
for _ in $(seq 1 15); do [ "$($T display -p -t "$CA" '#{@pitwall_codex_title_turn}')" = title-turn ] && break; sleep 0.1; done
codex_title '[ ! ] Action Required | Ship the docs | proj'
for _ in $(seq 1 15); do [ "$(state "$CA")" = asking ] && break; sleep 0.1; done
eq "queued Codex questions take priority while the turn keeps working" "$(state "$CA") $($T display -p -t "$CA" '#{@pitwall_state}')" "asking working"
title_ref=$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" ls | awk '$2 ~ /\/cxa$/ { print $1 }')
eq "a title alone cannot authorize an answer key" \
  "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" answer "$title_ref" 1 2>&1 | grep -c 'not asking')" 1
codex_turn PostToolUse title-turn
codex_title '[ . ] Action Required | Ship the docs | proj'
eq "another tool event cannot hide Codex's pending questions" "$(state "$CA")" asking
codex_title '⠙ Ship the docs | proj'
for _ in $(seq 1 15); do [ "$(state "$CA")" = working ] && break; sleep 0.1; done
eq "a Codex turn returns to Working after the questions are answered" "$(state "$CA")" working
codex_title 'Ship the docs | proj'
for _ in $(seq 1 15); do [ "$(state "$CA")" = done ] && break; sleep 0.1; done
eq "Codex title returning to rest settles a turn that sent no terminal hook" "$(state "$CA")" done
codex_turn PostToolUse title-turn
eq "a late tool result cannot revive a turn settled by the title" "$(state "$CA")" done
codex_turn Interrupt title-turn
eq "a real interruption can still correct a provisional title finish" "$(state "$CA")" idle
codex_turn UserPromptSubmit fourth
codex_title 'Ship more docs | proj'
eq "a plain title alone cannot settle an active Codex turn" "$(state "$CA")" working
codex_title '⠙ Ship more docs | proj'
for _ in $(seq 1 15); do [ "$($T display -p -t "$CA" '#{@pitwall_codex_title_turn}')" = fourth ] && break; sleep 0.1; done
codex_turn PermissionRequest fourth
codex_title 'Ship more docs | proj'
eq "title recovery leaves a pending approval alone" "$(state "$CA")" asking

old_turn=018d0000-0001-7000-8000-000000000000
next_turn=018d0000-0002-7000-8000-000000000000
codex_turn UserPromptSubmit "$old_turn"
codex_turn Interrupt "$old_turn"
codex_turn PreToolUse "$next_turn"
eq "a Codex goal can start a newer turn without UserPromptSubmit" "$($T display -p -t "$CA" '#{E:@pitwall-state-fmt} #{@pitwall_turn}')" "working $next_turn"
codex_turn Stop "$old_turn"
eq "an older Codex Stop cannot settle a goal continuation" "$(state "$CA")" working
codex_turn Stop "$next_turn"
eq "the goal continuation finishes normally" "$(state "$CA")" done

echo "{\"session_id\":\"cl-1\",\"cwd\":\"$FAKE\"}" | TMUX="$SOCK,0,0" TMUX_PANE='' "$ROOT/bin/pitwall-hook" UserPromptSubmit claude
eq "a Claude hook without tmux finds the one Claude in its directory" "$($T display -p -t "$CL" '#{@pitwall_state} #{@pitwall_name}')" "working $(basename "$FAKE")"
echo '{"session_id":"cl-1","reason":"other"}' | TMUX="$SOCK,0,0" TMUX_PANE="$CL" "$ROOT/bin/pitwall-hook" SessionEnd claude; sleep 2.6
eq "a session that ends while its agent runs on (a resume, a reaped session) is not gone" "$($T display -p -t "$CL" '#{@pitwall_state}')" working

# Claude can display a parked job in a routed tab. Only the worker gets turn events.
parked="$FAKE/claude"
worker=01234567-aaaa-bbbb-cccc-000000000001
mkdir -p "$parked/sessions" "$parked/jobs/01234567"
echo '{}' >"$parked/jobs/01234567/state.json"
other=$($T new-window -d -P -F '#{pane_id}' -t s: -n other -c "$FAKE" "exec $FAKE/2.1.327 300")
hook "$other" SessionStart '{"session_id":"cl-2"}' claude
owner_pid=$($T display -pt "$CL" '#{pane_pid}')
owner_win=$($T display -pt "$CL" '#{window_id}')
park_owner() {
  printf '{"pid":%s,"kind":"interactive","sessionId":"cl-1","tmux":"before-move:%s.%s","status":"idle","parkedJobId":"%s"}' \
    "$owner_pid" "$owner_win" "$CL" "$1" >"$parked/sessions/$owner_pid.json"
}
park_worker() {
  printf '{"pid":%s,"kind":"bg","sessionId":"%s","status":"%s","statusUpdatedAt":%s000,"jobId":"01234567"}' \
    "$$" "$worker" "$1" "$2" >"$parked/sessions/$$.json"
}
park_event() {
  printf '{"session_id":"%s","cwd":"%s","background_tasks":[]}' "$worker" "$FAKE" |
    CLAUDE_CONFIG_DIR="$parked" TMUX="$SOCK,0,0" TMUX_PANE='' "$ROOT/bin/pitwall-hook" "$1" claude
}
park_owner 01234567
park_worker busy "$(date +%s)"
$T set -pt "$CL" @pitwall_state idle \; set -pt "$CL" @pitwall_since 1
parent_record="$XDG_STATE_HOME/pitwall/lanes/cl-1"
saved_parent=$(cat "$parent_record")
eq "the parked owner has a real recovery record" "$(cut -f2 "$parent_record")" cl-1
park_route() {
  CLAUDE_CONFIG_DIR="$parked" TMUX="$SOCK,0,0" sh -c 'DIR=$1; HOOK=$1/bin/pitwall-hook; . "$DIR/lib/pitwall-preview.sh"; reconcile_claude_jobs' sh "$ROOT"
}
park_route
eq "routing recovers a busy parked job despite two agents sharing the directory" "$(state "$CL") $(state "$other")" "working idle"
# Transferring a turn to a job can leave a temporary session on the pane.
$T set -pt "$CL" @pitwall_session temporary \; set -pt "$CL" @pitwall_transcript "$FAKE/temporary.jsonl" \; \
  set -pt "$CL" @pitwall_state idle \; set -pt "$CL" @pitwall_since 1 \; set -pu -t "$CL" @pitwall_claude_job
cat >"$parked/ps" <<'EOF'
#!/bin/sh
[ "$2" = "$OWNER_TTY" ] || exit 1
echo "$OWNER_PID 42 claude --resume"
echo "42 42 /usr/local/bin/claude attach $ATTACH_JOB"
EOF
chmod +x "$parked/ps"
attached_route() {
  PATH="$parked:$PATH" OWNER_TTY="$($T display -pt "$CL" '#{pane_tty}')" OWNER_PID="$owner_pid" ATTACH_JOB="$1" park_route
}
touch "$FAKE/cl-1.jsonl" "$FAKE/temporary.jsonl"
attached_route 01234567
eq "a session with its own transcript is never replaced" "$($T display -pt "$CL" '#{@pitwall_session}')" temporary
rm "$FAKE/temporary.jsonl"
attached_route deadbeef
eq "a different attached job cannot replace a pane session" "$($T display -pt "$CL" '#{@pitwall_state} #{@pitwall_session}')" "idle temporary"
attached_route 01234567
eq "the foreground attachment recovers the busy owner and its transcript" \
  "$($T display -pt "$CL" '#{@pitwall_state} #{@pitwall_session} #{@pitwall_transcript}')" "working cl-1 $FAKE/cl-1.jsonl"
park_event PermissionRequest
park_event ParkedStatus
eq "a busy worker cannot hide an approval" "$(state "$CL")" asking
park_event PostToolUse
eq "a parked tool resumes the same lane" "$(state "$CL")" working
park_event Stop
eq "a parked completion keeps the owner's conversation and restore record" \
  "$($T display -pt "$CL" '#{@pitwall_state} #{@pitwall_session}') $(cat "$parent_record")" "done cl-1 $saved_parent"
park_event UserPromptSubmit
eq "a parked turn starts again without a pane hint" "$(state "$CL")" working
park_worker idle 1
park_event ParkedStatus
eq "a stale worker status cannot settle newer work" "$(state "$CL")" working
$T set -pt "$CL" @pitwall_since 1
park_worker idle "$(date +%s)"
park_event ParkedStatus
eq "a missed worker completion becomes unread" "$(state "$CL")" done
park_event UserPromptSubmit
$T set -pt "$CL" @pitwall_since 1
park_worker shell "$(date +%s)"
park_event ParkedStatus
eq "a background shell alone does not keep a parked turn working" "$(state "$CL")" done
park_event UserPromptSubmit
worker_log="$FAKE/worker log.jsonl"
parent_log="$FAKE/parent.jsonl"
$T set -pt "$CL" @pitwall_transcript "$parent_log"
printf '{"session_id":"%s","transcript_path":"%s","background_tasks":[{"id":"job-1","type":"shell","status":"running","command":"gh run watch 123"}]}' "$worker" "$worker_log" |
  CLAUDE_CONFIG_DIR="$parked" TMUX="$SOCK,0,0" TMUX_PANE='' "$ROOT/bin/pitwall-hook" Stop claude
park_reconcile() {
  TMUX="$SOCK,0,0" sh -c 'DIR=$1; TAB=$(printf "\t"); feature_use() { :; }; . "$DIR/lib/pitwall-preview.sh"; reconcile_monitors "$2"' sh "$ROOT" "$owner_win"
}
park_finished() {
  printf '%s\n' '{"type":"queue-operation","operation":"enqueue","sessionId":"'"$1"'","content":"<task-notification>\n<task-id>job-1</task-id>\n<status>completed</status>\n</task-notification>"}'
}
park_finished wrong-session >"$worker_log"
park_reconcile
eq "a foreign notification cannot finish a parked watch" "$($T display -pt "$CL" '#{@pitwall_monitors}')" 1
park_finished "$worker" >>"$worker_log"
park_reconcile
eq "a parked watch ends on the worker transcript and preserves the parent" \
  "$($T display -pt "$CL" '#{@pitwall_monitors} #{@pitwall_session} #{@pitwall_transcript}')" "0 cl-1 $parent_log"
other_pid=$($T display -pt "$other" '#{pane_pid}')
printf '{"pid":%s,"kind":"interactive","sessionId":"cl-2","status":"idle","parkedJobId":"01234567"}' \
  "$other_pid" >"$parked/sessions/$other_pid.json"
park_event PreToolUse
eq "two owners of a worker are ambiguous" "$(state "$CL") $(state "$other")" "done idle"
rm "$parked/sessions/$other_pid.json"
$T kill-pane -t "$other"
park_owner 98765432
park_event PreToolUse
eq "a detached worker cannot take over the last agent in its directory" "$($T display -pt "$CL" '#{@pitwall_state} #{@pitwall_session}')" "done cl-1"
OC=$($T new-window -d -P -F '#{pane_id}' -t s: -n oc -c "$FAKE" "exec $FAKE/opencode 300"); sleep 0.3
eq "other agents are lanes before any hook, opencode here" "$($T display -p -t "$OC" '#{E:@pitwall-state-fmt}')" idle
$T kill-pane -t "$CA" \; kill-pane -t "$CB" \; kill-pane -t "$CL" \; kill-pane -t "$OC"

# After /new, the Hermes gateway has neither a pane hint nor a cwd for the new session.
HA=$($T new-window -d -P -F '#{pane_id}' -t s: -n ha -c "$FAKE/proj" "exec $FAKE/hermes 300")
HB=$($T new-window -d -P -F '#{pane_id}' -t s: -n hb -c "$FAKE/proj" "exec $FAKE/hermes 300")
$T select-pane -t "$HA" -T hermes \; select-pane -t "$HB" -T hermes
mkdir -p "$FAKE/home/terminal-sessions"
hermes_breadcrumb() {
  tty=$($T display -p -t "$1" '#{pane_tty}' | tr / -)
  printf '{"session_id": "%s", "cwd": "%s", "ts": %s}' "$2" "$FAKE/proj" "$(date +%s)" >"$FAKE/home/terminal-sessions/tty$tty"
}
hermes_breadcrumb "$HA" hermes-other
hermes_breadcrumb "$HB" hermes-new
hermes_breadcrumb "$P1" hermes-new # a stale marker in a plain shell
hermes_event() {
  printf '{"session_id": "%s", "cwd": "%s"}' "$1" "$FAKE/home" |
    TMUX="$SOCK,0,0" TMUX_PANE='' HERMES_HOME="$FAKE/home" "$ROOT/bin/pitwall-hook" "$2" hermes
}
hermes_event hermes-new UserPromptSubmit
eq "a Hermes gateway turn after /new updates the correct terminal" "$($T display -p -t "$HB" '#{@pitwall_session} #{@pitwall_state}')" "hermes-new working"
eq "the second Hermes lane in the same directory stays idle" "$(state "$HA")" idle
hermes_event hermes-new Stop
eq "the Hermes gateway turn clears the spinner on completion" "$(state "$HB")" done
eq "the Hermes restore record uses the lane's directory" "$(cut -f3 "$XDG_STATE_HOME/pitwall/lanes/hermes-new" 2>/dev/null)" "$(cd "$FAKE/proj" && pwd -P)"
$T kill-pane -t "$HA" \; kill-pane -t "$HB"

# A window moving out leaves no gap (tmux renumbers only on close), even when moved by hand; records follow.
$T set -g renumber-windows on \; new-session -d -s r -n ra \; new-window -d -t r:1 -n rb \; new-window -d -t r:2 -n rc
$T set -p -t r:rc @pitwall_session s-rc \; set -p -t r:ra @pitwall_session s-ra
printf 'claude\ts-rc\t/tmp\tr\t2\trc\t0\t1\t%s\n' "$now" >"$XDG_STATE_HOME/pitwall/lanes/s-rc"
printf 'claude\ts-ra\t/tmp\tr\t0\tra\t0\t1\t%s\n' "$now" >"$XDG_STATE_HOME/pitwall/lanes/s-ra"
$T move-window -d -s r:ra -t '=s:'
i=0; until [ "$($T list-windows -t '=r' -F '#I' | tr '\n' ' ')" = "0 1 " ] || [ $i -ge 30 ]; do sleep 0.1; i=$((i + 1)); done
sleep 0.2
eq "moving a window out renumbers what stays" "$($T list-windows -t '=r' -F '#I:#W' | tr '\n' ' ')" "0:rb 1:rc "
eq "the records of the windows that shifted follow" "$(cut -f5 "$XDG_STATE_HOME/pitwall/lanes/s-rc")" 1
eq "and the moved window's own record, moved by hand" "$(cut -f4,5 "$XDG_STATE_HOME/pitwall/lanes/s-ra")" "s	$($T list-windows -t '=s' -F '#I #W' | awk '$2 == "ra" { print $1 }')"
$T kill-session -t r \; kill-window -t s:ra

# --- the tabs layout: workspaces as tab groups on top, limits and the machine on the panes' bottom rule ---------
$T set -g @pitwall-layout tabs \; set -g @pitwall-system off \; set -g @pitwall-quota off
$T run-shell "'$ROOT/pitwall.tmux'"; $T run-shell "'$ROOT/pitwall.tmux'"
eq "tabs: the status line moves to the top" "$($T show -gv status-position)" top
eq "tabs: its first line is pitwall's, set once" "$($T show -gv 'status-format[0]')" '#{E:@pitwall-tabs-fmt}'
eq "tabs: the bottom bar is the panes' bottom border" "$($T show -gwv pane-border-status)" bottom
$T set -p -t "$P1" @pitwall_state asking \; set -p -t "$P2" @pitwall_state done \; set -g @pitwall_quota 'Q-LIMITS' \; set -g @pitwall_clock '10:24 19 Nov'
eq "tabs: another workspace is a pill with who waits there" "$($T display -p -t s:one '#{E:@pitwall-tabs-fmt}' | sed 's/#\[[^]]*\]//g' | grep -c 's ◆1 ✓1')" 1
eq "tabs: the bottom rule carries the limits and the clock" "$($T display -p -t "$P2" '#{E:@pitwall-rule-fmt}' | sed 's/#\[[^]]*\]//g' | tr -s ' ')" " Q-LIMITS 10:24 "
$T set -g @pitwall-theme light \; set -g @pitwall_quota '#[fg=#{E:@pitwall-tone-warn}]Q-LIMITS'
eq "light: the tab strip and bottom rule both use a light surface" \
  "$($T display -p -t "$P2" '#{E:@pitwall-tabs-fmt} #{E:@pitwall-rule-fmt}' | grep -o 'fill=#f3f3f0' | wc -l | tr -d ' ')" 2
eq "light: cached quota uses the current palette" \
  "$($T display -p -t "$P2" '#{E:@pitwall-rule-fmt}' | grep -Fc '#[fg=#854600]Q-LIMITS')" 1
$T set -g @pitwall-theme dark
eq "dark: the same cached quota renders with the dark palette" \
  "$($T display -p -t "$P2" '#{E:@pitwall-rule-fmt}' | grep -Fc '#[fg=#f59e0b]Q-LIMITS')" 1
$T set -gu @pitwall-theme
eq "the machine sampler reads at least the cpu" "$("$ROOT/bin/pitwall-sys" --once | grep -c '^cpu [0-9]*%')" 1
$T set -g @pitwall-layout inline \; run-shell "'$ROOT/pitwall.tmux'"
eq "switching back gives the theme its status line again" "$($T show -gv status-position) $($T show -gwv pane-border-status)" "bottom off"
eq "and tmux its own first line" "$($T show -gv 'status-format[0]' | grep -c pitwall-tabs)" 0

# --- install: Hermes's YAML gets a block appended, never rewritten -----------------------------------------------
H=$(mktemp -d); ISOLATED="$ISOLATED $H"; mkdir -p "$H/.claude/skills" "$H/.codex" "$H/.hermes" "$H/bin"
cat >"$H/bin/claude" <<'SH'
#!/bin/sh
printf '%s (Claude Code)\n' "$FIXTURE_CLAUDE_VERSION"
SH
chmod +x "$H/bin/claude"
printf '# my notes\nmodel: x\n' >"$H/.hermes/config.yaml"
FIXTURE_CLAUDE_VERSION=2.1.77 PATH="$H/bin:$PATH" HOME=$H HERMES_HOME= "$ROOT/bin/pitwall" install --write >/dev/null
eq "install skips StopFailure for older Claude versions" "$(grep -c StopFailure "$H/.claude/settings.json")" 0
FIXTURE_CLAUDE_VERSION=2.1.78 PATH="$H/bin:$PATH" HOME=$H HERMES_HOME= "$ROOT/bin/pitwall" install --write >/dev/null
eq "install wires Codex interruption and session shutdown hooks" "$(python3 -c 'import json, sys; print({"Interrupt", "SessionEnd"} <= json.load(open(sys.argv[1]))["hooks"].keys())' "$H/.codex/hooks.json")" True
eq "install wires StopFailure only for Claude" "$(python3 -c 'import json, sys; print(*("StopFailure" in json.load(open(path))["hooks"] for path in sys.argv[1:]))' "$H/.claude/settings.json" "$H/.codex/hooks.json")" 'True False'
eq "install wires SubagentStop only for Claude" "$(python3 -c 'import json, sys; print(*("SubagentStop" in json.load(open(path))["hooks"] for path in sys.argv[1:]))' "$H/.claude/settings.json" "$H/.codex/hooks.json")" 'True False'
eq "install links the agents' skill where an agent keeps skills" "$(readlink "$H/.claude/skills/pitwall" 2>/dev/null | sed 's|.*/skills/|skills/|')" skills/pitwall
eq "install appends seven Hermes hooks, tool calls included" "$(grep -c 'pitwall-hook .* hermes$' "$H/.hermes/config.yaml")" 7
eq "and keeps what was there, comments too" "$(head -2 "$H/.hermes/config.yaml" | tr '\n' ' ')" "# my notes model: x "
HOME=$H HERMES_HOME= "$ROOT/bin/pitwall" install --write >/dev/null
eq "a second install adds nothing" "$(grep -c '^hooks:' "$H/.hermes/config.yaml") $(grep -c 'pitwall-hook' "$H/.hermes/config.yaml")" "1 7"
awk '!/post_tool_call/ { print } /post_tool_call/ { getline; getline }' "$H/.hermes/config.yaml" >"$H/old" && mv "$H/old" "$H/.hermes/config.yaml"
HOME=$H HERMES_HOME= "$ROOT/bin/pitwall" install --write >/dev/null
eq "an older install, its block last in the file, gets the tool-call hook added at the end" "$(grep -c 'pitwall-hook' "$H/.hermes/config.yaml") $(tail -3 "$H/.hermes/config.yaml" | head -1)" "7   post_tool_call:"
printf 'hooks:\n  pre_tool_call: []\n' >"$H/.hermes/config.yaml"
eq "a config with its own hooks: block is left alone, the lines printed" "$(HOME=$H HERMES_HOME= "$ROOT/bin/pitwall" install --write | grep -c 'add these under it')$(grep -c pitwall "$H/.hermes/config.yaml")" 10

# --- pitwall up: a workspace from a small file; what is there stays, what is missing comes back ------------------
UPD="$XDG_CONFIG_HOME/pitwall/up"; mkdir -p "$UPD"; UPJ=$(mktemp -d "$ROOT/.up.XXXXXX"); ISOLATED="$ISOLATED $UPJ"; mkdir -p "$UPJ/sub"
printf '# a test recipe\nworkspace = "uplab"\ndir = "%s"\n\n[[tab]]\nname = "one"\nrun = "sleep 300"   # a comment\n\n[[tab]]\nname = "two"\ndir = "sub"\nrun = "sleep 301"\n[[tab.pane]]\nrun = "sleep 302"\n' "$UPJ" >"$UPD/demo.toml"
up() { TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" up "$@" </dev/null; }
up --dry demo >/dev/null
eq "up --dry makes nothing" "$($T has-session -t '=uplab' 2>/dev/null && echo made || echo none)" none
up demo >/dev/null
eq "up makes the workspace and its tabs, a tab's dir relative to the workspace's" "$($T list-windows -t '=uplab' -F '#W' | tr '\n' ' ')$($T display -p -t '=uplab:two' '#{window_panes}')" "one two 2"
eq "and a relative dir lands in the workspace's folder" "$($T display -p -t '=uplab:two.1' '#{pane_start_path}' | sed "s|.*/||")" sub
eq "again, it keeps what is there and opens nothing" "$(up demo | grep -c 'already up') $($T list-windows -t '=uplab' | wc -l | tr -d ' ')" "2 2"
$T kill-window -t '=uplab:one'
eq "a tab closed by mistake comes back, alone" "$(up demo | grep -c '✓ one') $($T list-windows -t '=uplab' -F '#W' | sort | tr '\n' ' ')" "1 one two "
eq "up --list says it is up" "$(TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" up --list | awk '$1 == "demo" { print $5 }')" up
printf 'name = "repo"\nworkspace = "uprepo"\n[[tab]] name = "r1"\nrun = "sleep 303"\n' >"$UPJ/.pitwall.toml"
up "$UPJ" >/dev/null 2>&1
eq "a repo's recipe it has not run before needs a yes" "$($T has-session -t '=uprepo' 2>/dev/null && echo ran || echo asked)" asked
up --yes "$UPJ" >/dev/null; $T kill-session -t '=uprepo'; up repo >/dev/null 2>&1
eq "once trusted it runs, and is known by its name" "$($T list-windows -t '=uprepo' -F '#W' 2>/dev/null)" r1
i=0; until [ "$($T display -p -t '=uplab:two.2' '#{pane_current_command}')" = sleep ] || [ $i -ge 60 ]; do sleep 0.1; i=$((i + 1)); done
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" up --save uplab >/dev/null
eq "up --save writes the recipe back from the open workspace" "$(grep -c '^\[\[tab\]\]' "$UPD/uplab.toml") $(grep -c 'run = "sleep 302"' "$UPD/uplab.toml")" "2 1"
$T new-window -d -t '=uplab:' -n three "sleep 304"
i=0; until grep -q 'name = "three"' "$UPD/uplab.toml" || [ $i -ge 80 ]; do sleep 0.1; i=$((i + 1)); done
eq "a saved recipe follows the workspace: a tab opened is written in" "$(grep -c 'name = "three"' "$UPD/uplab.toml")" 1
printf '# mine now\n' >>"$UPD/uplab.toml"; $T new-window -d -t '=uplab:' -n four "sleep 305"; sleep 3
eq "edited by hand, it is left alone" "$(grep -c 'name = "four"' "$UPD/uplab.toml") $(tail -1 "$UPD/uplab.toml")" "0 # mine now"
mkdir -p "$UPJ/bin"
cat >"$UPJ/bin/mv" <<'SH'
#!/bin/sh
"${PITWALL_TEST_MV}" "$@" || exit
for dest do :; done
if [ "$dest" = "$PITWALL_TEST_RECIPE" ]; then printf '# edited immediately after save\n' >>"$dest"; fi
SH
chmod +x "$UPJ/bin/mv"
REAL_MV=$(command -v mv)
TMUX="$SOCK,0,0" PATH="$UPJ/bin:$PATH" PITWALL_TEST_MV="$REAL_MV" PITWALL_TEST_RECIPE="$UPD/uplab.toml" \
  "$ROOT/bin/pitwall" up --save uplab >/dev/null
$T set-hook -gu 'after-new-window[77]'
$T new-window -d -t '=uplab:' -n five 'sleep 306'
TMUX="$SOCK,0,0" "$ROOT/bin/pitwall" _autosave uplab
eq "an edit immediately after a save stays out of the generated checksum" \
  "$(grep -c 'name = "five"' "$UPD/uplab.toml") $(tail -1 "$UPD/uplab.toml")" "0 # edited immediately after save"
$T run-shell "'$ROOT/pitwall.tmux'"
$T kill-session -t '=uplab' \; kill-session -t '=uprepo'
printf 'workspace = "upses"\n[[tab]]\nname = "a"\nagent = "fakeagent"\nsession = "s-42"\n' >"$UPD/ses.toml"
$T set -g @pitwall-resume-fakeagent 'fakeagent --resume {id}'
eq "a saved session is the one resumed" "$(up --dry ses | grep -c 'fakeagent, resumed')" 1
$T set -gu @pitwall-resume-fakeagent

# --- the dashboard, driven like a person would: keys in, screen out ---------------------------------------------
# Its own server with four known lanes (alpha, beta, gamma in lab; delta in oss), the dashboard in a pane of its own.
B="tmux -L pitwall-dash-$$"
trap '$T kill-server 2>/dev/null; $B kill-server 2>/dev/null; rm -rf $ISOLATED' EXIT
$B -f /dev/null new-session -d -s lab -n alpha -x 150 -y 45
$B set -g allow-set-title off 2>/dev/null # the tasks stay the test's (tmux 3.4 has no such option, nor a shell that sets titles)
$B new-window -d -t lab -n beta \; new-window -d -t lab -n gamma \; new-session -d -s oss -n delta
$B set-environment -g XDG_CONFIG_HOME "$XDG_CONFIG_HOME" \; set-environment -g XDG_STATE_HOME "$XDG_STATE_HOME" \; set-environment -g XDG_DATA_HOME "$XDG_DATA_HOME"
$B run-shell "'$ROOT/pitwall.tmux'"
eq "the dashboard is on prefix Space, the board and the workspace picker are gone" "$($B list-keys -T prefix | grep pitwall-dash | grep -c ' Space ') $($B list-keys -T prefix | grep -c 'pitwall-board\|pitwall-ws')" "1 0"
$B bind A display-popup "'/old/bin/pitwall-board'" \; bind W display-popup "'/old/bin/pitwall-ws'" \; bind B display-popup mine
$B run-shell "'$ROOT/pitwall.tmux'"
eq "an upgrade frees the keys the board and the picker had, and only those" "$($B list-keys -T prefix | grep -c 'pitwall-board\|pitwall-ws') $($B list-keys -T prefix | grep -c 'display-popup mine')" "0 1"
lane() { $B set -p -t "$1" @pitwall_state "$2" \; set -p -t "$1" @pitwall_harness codex \; select-pane -t "$1" -T "task of ${1#*:}"; }
lane lab:alpha asking; lane lab:beta idle; lane lab:gamma working; lane oss:delta idle
TRANSCRIPT="$XDG_STATE_HOME/gamma.jsonl"
printf '{"type":"turn_context","payload":{"model":"fixture-model"}}\n' >"$TRANSCRIPT"
$B set -p -t lab:gamma @pitwall_transcript "$TRANSCRIPT"
BASH_BIN=bash # the dashboard runs on the bash pitwall.tmux would pick
for b in /opt/homebrew/bin/bash /usr/local/bin/bash; do [ -x "$b" ] && BASH_BIN=$b && break; done
touch "$PLUG/demo/loading" "$PLUG/demo/first-page"
QB_SOCKET=$($B display -p '#{socket_path}')
eq "QWERTY is the default navigation layout" \
  "$(TMUX="$QB_SOCKET,0,0" "$ROOT/bin/pitwall" settings keyboard-layout)" qwerty
keyboard_config="$XDG_CONFIG_HOME/keyboard-test"
keyboard_offline() {
  TMUX="$keyboard_config/offline.sock,0,0" XDG_CONFIG_HOME="$keyboard_config" "$ROOT/bin/pitwall" settings keyboard-layout "$@"
}
keyboard_offline colemak
eq "keyboard layout can be configured before tmux starts" "$(keyboard_offline)" colemak
eq "invalid keyboard layout leaves the saved preference intact" \
  "$(keyboard_offline invalid >/dev/null 2>&1 || keyboard_offline)" colemak
$B new-session -d -s qwerty-ui -x 150 -y 45 \
  "env TERM=xterm-256color PITWALL_FROM='$($B display -p -t '=lab:alpha' '#{pane_id}')' '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
qwerty_screen() { $B capture-pane -p -t qwerty-ui; }
i=0
while ! qwerty_screen | grep -q '▌.*alpha' && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
qwerty_before=$(qwerty_screen | grep '▌' | head -1)
$B send-keys -t qwerty-ui C-j
i=0
while [ "$(qwerty_screen | grep '▌' | head -1)" = "$qwerty_before" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
qwerty_after=$(qwerty_screen | grep '▌' | head -1)
eq "QWERTY Control-J moves instead of opening the highlighted pane" \
  "$(test -n "$qwerty_after" && test "$qwerty_after" != "$qwerty_before" && echo moved)" moved
$B send-keys -t qwerty-ui C-k
i=0
while [ "$(qwerty_screen | grep '▌' | head -1)" != "$qwerty_before" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "QWERTY Control-K returns to the previous row" "$(qwerty_screen | grep '▌' | head -1)" "$qwerty_before"
$B send-keys -t qwerty-ui Right
i=0
while ! qwerty_screen | grep -q 'ACTIONS ON ALPHA' && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
qwerty_action=$(qwerty_screen | grep '▌' | head -1)
$B send-keys -t qwerty-ui j
i=0
while [ "$(qwerty_screen | grep '▌' | head -1)" = "$qwerty_action" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "QWERTY J moves within the actions menu" \
  "$(qwerty_screen | grep '▌' | grep -c 'Answer:')" 1
$B send-keys -t qwerty-ui k
i=0
while [ "$(qwerty_screen | grep '▌' | head -1)" != "$qwerty_action" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "QWERTY K moves back within the actions menu" "$(qwerty_screen | grep '▌' | head -1)" "$qwerty_action"
$B send-keys -t qwerty-ui Enter
i=0
while $B has-session -t '=qwerty-ui' 2>/dev/null && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "Return still runs the highlighted QWERTY action" "$($B has-session -t '=qwerty-ui' 2>/dev/null || echo closed)" closed
$B set -g @pitwall-keyboard-layout colemak
$B new-session -d -s ui -x 150 -y 45 "env TERM=xterm-256color '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
screen() { $B capture-pane -p -t ui; }
until_screen() { # until_screen <grep pattern> [absent]: wait up to 4 s for the screen to show (or lose) it
  i=0
  while [ $i -lt 40 ]; do
    if [ "${2:-}" = absent ]; then screen | grep -q -- "$1" || return 0; else screen | grep -q -- "$1" && return 0; fi
    sleep 0.1; i=$((i + 1))
  done
  echo "FAIL  the dashboard never showed${2:+ the absence of} '$1'"; fail=1 # a timeout is a failure, not a skipped check
  return 1
}
keys() { $B send-keys -t ui "$@"; sleep 0.3; }
esc() { $B send-keys -t ui Escape; sleep 1.2; } # on bash 3.2 a lone esc waits a second to rule out an arrow
row() { screen | grep -E "[○◆✓⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] $1 "; }
lanes_shown() { screen | grep -cE '[○◆✓⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] (alpha|beta|gamma|gam2|delta) '; }

until_screen delta && eq "the dashboard lists every lane" "$(lanes_shown)" 4
eq "with the search empty, who waits for you comes first" "$(screen | grep -A1 'WAITING FOR YOU' | grep -c '◆ alpha')" 1
eq "the Lanes footer keeps Git and editor shortcuts in the actions menu" "$(screen | tail -1 | grep -c 'diff nvim git pr')" 0
$B resize-window -t ui: -x 76 -y 25
until_screen '^─\{76\}$'
until_screen 'shift-tab  previous'
eq "the narrow Lanes footer keeps the actions shortcut and frees ctrl-z" \
  "$(screen | tail -4 | grep -c '→  actions') $(screen | tail -4 | grep -c 'ctrl-z')" '1 0'
keys -l '?'
until_screen 'Tab states · Esc back'
keys NPage
until_screen 'esc ←.*back'
keys Tab
until_screen 'Tab keys · Esc back'
eq "the state legend explains all states in a narrow terminal" \
  "$(screen | grep -cE '^  .  (Needs you|Working|Monitoring|Review|Draft|Idle|Failed|Gone) +[A-Z]')" 8
esc
until_screen 'WAITING FOR YOU'
$B resize-window -t ui: -x 150 -y 45
keys Right
until_screen 'Open the worktree.s diff in lumen'
until_screen 'Open the folder in nvim'
until_screen 'Open the branch.s PR'
esc
# Questions and unread results are reachable directly from Lanes.
$B link-window -d -s lab:beta -t oss:
lane oss:delta asking; lane lab:beta done
$B set -p -t lab:alpha @pitwall_since "$((now - 1200))" \; set -p -t oss:delta @pitwall_since "$((now - 600))" \; set -p -t lab:beta @pitwall_since "$((now - 1800))"
$B set -p -t lab:alpha @pitwall_question 'Approve the fixture?'
archive="$XDG_STATE_HOME/pitwall/handoffs"
mkdir -p "$archive"
printf 'Saved before the update\n' >"$archive/a1000000000000000000000000000000.md"
$B set -p -t lab:gamma @pitwall_handoff a1000000000000000000000000000000 \; set -pF -t lab:gamma @pitwall_handoff_recipient '#{pane_pid}:#{@pitwall_session}'
keys C-z
until_screen 'lanes · workspaces'
until_screen 'F1 Needs you (2) · F2 Unread (1)'
keys -l legend
until_screen 'Open state legend' && keys Enter
until_screen 'A background watcher is running.'
esc
until_screen '❯ legend▏'
esc
keys -l inbox
until_screen 'New workspace «inbox»'
eq "search no longer offers the Inbox command" "$(screen | grep -c 'Open Inbox')" 0
keys F1
until_screen '❯ inbox▏'
esc
keys F1
until_screen '❯ state:needs-you▏' && until_screen '◆ delta' && eq "F1 finds requests across workspaces" "$(lanes_shown)" 2
until_screen 'Approve the fixture?'
eq "Lanes ignores an old queued handoff and preserves its note" \
  "$(screen | grep -cE '^[^│]*(HANDOFFS|lab/gamma)[^│]*│') $(cat "$archive/a1000000000000000000000000000000.md")" "0 Saved before the update"
esc
# The CSI form is used by some terminals, while tmux's named F2 sends SS3.
keys -H 1b 5b 31 32 7e
until_screen '❯ state:done▏' && until_screen '✓ beta' && eq "F2 counts a linked unread lane once across workspaces" "$(lanes_shown)" 1
$B unlink-window -t oss:beta
keys Right
until_screen 'Mark as read'
$B set -pF -t lab:beta @pitwall_review_generation '#{e|+|:#{?#{@pitwall_review_generation},#{@pitwall_review_generation},0},1}'
keys k
until_screen 'the lane changed'
eq "Mark as read leaves a newer completion in the same second unread" "$($B display -p -t lab:beta '#{@pitwall_state}')" done
keys -l beta; keys Right
until_screen 'Mark as read' && keys k
until_screen 'beta marked as read'
eq "Mark as read affects only the selected completion" "$($B display -p -t lab:beta '#{@pitwall_state}') $($B display -p -t lab:alpha '#{@pitwall_state}') $($B display -p -t oss:delta '#{@pitwall_state}')" "idle asking asking"
until_screen 'F1 Needs you (2)' && until_screen 'F2 Unread' absent
keys F2
until_screen '❯ ▏'
eq "only available filters count as used" "$(pw features | awk '$1 == "filter-needs-you" {a=$4} $1 == "filter-unread" {d=$4} END { print a,d }')" '1 1'
lane oss:delta idle
$B set -pu -t lab:alpha @pitwall_question
until_screen 'WAITING FOR YOU'
keys -l beta; keys Right
until_screen 'Add to favorites' && keys -l '*'
until_screen 'FAVORITES' && eq "an idle favorite appears above asking lanes, exactly once" "$(screen | awk '/FAVORITES/{f=NR} /WAITING FOR YOU/{w=NR} END{print (f && f<w)}') $(row beta | grep -c '★') $(lanes_shown)" "1 1 4"
keys -l lab
eq "favorites lead matching lanes in search" "$(screen | grep '▌' | grep -c 'beta ★')" 1
esc; keys C-f
for st in working done asking gone idle; do
  lane lab:beta "$st"
  case $st in working) symbol='[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]' ;; done) symbol=✓ ;; asking) symbol=◆ ;; gone) symbol=✗ ;; idle) symbol=○ ;; esac
  until_screen "$symbol beta ★" && eq "the favorite stays first in state grouping while $st" "$(screen | grep -A1 FAVORITES | grep -c 'beta ★') $(screen | grep -Ec '[○◆✓✗⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] beta ★')" "1 1"
done
$B new-session -d -s fav-ui -x 150 -y 45 "env TERM=xterm-256color '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
i=0; until $B capture-pane -p -t fav-ui | grep -q 'beta ★' || [ $i -ge 40 ]; do sleep 0.1; i=$((i+1)); done
eq "another dashboard opens with the same favorite" "$($B capture-pane -p -t fav-ui | grep -A1 FAVORITES | grep -c 'beta ★')" 1
$B kill-session -t fav-ui
keys -l '*'
until_screen 'FAVORITES' absent && eq "unfavoriting returns the pane to its group and keeps it selected" "$(screen | grep '▌' | grep -c '○ beta') $(lanes_shown)" "1 4"
keys C-f
keys -l 'road'
until_screen 'Old road music' && eq "the last panel is searchable while the plugin is still fetching" "$(screen | grep '▌' | grep -c 'Old road music')" 1
rm "$PLUG/demo/first-page"
until_screen 'More road music' && eq "a second preview replaces the first and keeps the selected row" "$(screen | grep '▌' | grep -c 'More road music')" 1
rm -f "$PLUG/demo/loading"
until_screen 'Road music' && eq "the live result replaces the preview and keeps the selected row" "$(screen | grep '▌' | grep -c 'Road music')" 1
keys Enter
until_screen 'INSIDE COLLECTION' && keys -l 'second'
until_screen 'First item' absent && eq "the nested view filters its own rows" "$(screen | grep '▌' | grep -c 'Second item')" 1
eq "a detail page keeps the tab's pinned preview" "$(screen | grep -c '│ NOW PLAYING')" 1
touch "$PLUG/demo/action-wait"
keys Enter
until_screen 'Demo · Play item'
keys -l ' item'
until_screen '❯ second item▏'
rm "$PLUG/demo/action-wait"
until_screen 'playing i2' && eq "a slow action keeps typing responsive and leaves the filtered detail row selected" \
  "$(screen | grep '▌' | grep -c 'Second item')" 1
esc
until_screen 'First item' && esc
until_screen 'Road music' && eq "back restores the main search and the selected plugin row" "$(screen | grep -c '❯ road▏') $(screen | grep '▌' | grep -c 'Road music')" "1 1"
esc
keys -l del
until_screen alpha absent && eq "typing finds lanes" "$(lanes_shown) $(screen | grep -c 'ACTIONS ON DELTA')" "1 1"
keys -l xyz; $B send-keys -t ui BSpace BSpace BSpace; sleep 0.8
eq "a burst of backspaces lands, every one" "$(screen | grep -c '❯ del▏')" 1
esc
until_screen alpha && eq "esc empties the search" "$(lanes_shown)" 4
eq "a lane's task shows under it" "$(screen | grep -A1 '◆ alpha' | grep -c 'task of alpha')" 1
keys -l alpha; keys Right
until_screen 'ACTIONS ON ALPHA' && esc
eq "back from its actions, the cursor is still on the lane" "$(screen | grep '▌' | grep -c alpha)" 1
keys -l 1
until_screen 'answered 1 to alpha' && eq "1 answers the lane that asks, typed into its pane" "$($B capture-pane -p -t lab:alpha | grep -c '1$')" 1
$B send-keys -t lab:alpha C-u
keys C-n
eq "down skips the task line, to the next lane" "$(screen | grep '▌' | grep -cE '[○◆✓⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] ')" 1
keys C-f
until_screen '^ *WORKING' && eq "ctrl-f groups the lanes by state" "$(screen | grep -cE '^ *(WORKING|IDLE) *│')$(screen | grep -cE '^ *LAB *│')" 20
sleep 0.5; keys C-f # once the first redraw is on screen
until_screen '^ *LAB ' && eq "and again by workspace, remembered for the next opening" "$($B show -gv @pitwall_dash_group)" workspace
keys Tab
until_screen 'Settings · find a setting'
eq "the header shows only the three primary tabs in order" "$(screen | head -1 | grep -c 'Lanes.*Settings.*Plugins') $(screen | head -1 | grep -cE 'Demo|OpenTimeline|Usage|Planned')" "1 0"
keys Tab
until_screen 'Plugins · find an integration'
until_screen 'Demo.*♪'
keys Enter
until_screen 'QUEUE · 2 TRACKS' && eq "opening an integration shows its rows and summary" "$(screen | grep -c 'demo totals')" 1
eq "the row's preview is the plugin's, and names the lane it goes with" "$(screen | grep -c 'NOW PLAYING') $(screen | grep -c 'LANES')" "1 1"
keys Enter
until_screen 'playing t1' && eq "⏎ runs the row's first action through the plugin" "$(tail -1 "$PLUG/demo/acts")" "play t1"
keys C-y
until_screen 'copied: First song alpha' && eq "ctrl + its key runs the others, here a copy" "$($B show-buffer)" "First song alpha"
keys -l second
until_screen '▶ First song' absent && eq "the search filters its rows" "$(screen | grep -c 'Second song') $(screen | grep -c 'QUEUE · 1 TRACK')" "1 1"
keys C-k
until_screen 'playing t1' && eq "the pinned action keeps the filter and selection" "$(screen | grep -c '❯ second▏') $(screen | grep '▌' | grep -c 'Second song') $(screen | grep -c '│ NOW PLAYING')" "1 1 1"
esc
esc
until_screen 'Plugins · find an integration'
keys -l OpenTimeline
keys Enter
until_screen 'OPENTIMELINE IS NOT ANSWERING' && eq "OpenTimeline explains its unavailable server and offers commands" "$(screen | grep -c 'Try again\|Open the OpenTimeline repo')" 2
keys BTab
until_screen 'Settings · find a setting'
keys -l usage
keys Enter
until_screen 'SESSIONS' && eq "Settings opens Usage with every lane in the table" "$(screen | grep -c 'LANE  *AGENT  *MODEL  *CTX  *TOKENS  *CACHED  *COST  *TURNS  *TODAY  *WAITED') $(screen | grep -cE '(alpha|beta|gamma|delta)  +codex')" "1 4"
until_screen 'find sessions: lane'
usage_order() { sed 's/^▌/ /' | awk '$3 == "codex" && $2 ~ /^(alpha|beta|gamma|delta)$/ { print $2 }'; }
usage_rows=$(screen | usage_order)
keys NPage
until_screen "^▌.* $(printf '%s\n' "$usage_rows" | tail -1) "
page_screen=$(screen)
eq "Page Down reaches the last lane, skipping section text" "$(printf '%s\n' "$page_screen" | awk '/^▌/ { print $3; exit }')" "$(printf '%s\n' "$page_screen" | usage_order | tail -1)"
keys PPage
until_screen "^▌.* $(printf '%s\n' "$usage_rows" | head -1) "
page_screen=$(screen)
eq "Page Up returns to the first lane" "$(printf '%s\n' "$page_screen" | awk '/^▌/ { print $3; exit }')" "$(printf '%s\n' "$page_screen" | usage_order | head -1)"
keys -l gam
until_screen 'these lanes' && eq "in Usage the search finds sessions, and the total follows" "$(screen | grep -cE '(alpha|beta|gamma|delta)  +codex')" 1
until_screen 'transcript disk *[0-9][0-9.]* *[KMG]*i*B'
esc
esc
until_screen 'Settings · find a setting'
until_screen '❯ usage'
esc
keys BTab
until_screen 'WAITING FOR YOU' && eq "shift-tab returns to Lanes" "$(lanes_shown)" 4
keys BTab
until_screen 'Plugins · find an integration'
keys -l Demo
keys Enter
until_screen 'QUEUE · 2 TRACKS'
keys Right
until_screen 'ACTIONS ON THE TRACK'
keys BTab
until_screen 'Settings · find a setting'
keys BTab
until_screen 'WAITING FOR YOU' && eq "shift-tab leaves a plugin action menu and follows the primary tabs" "$(lanes_shown)" 4

keys -l alpha; keys Right
until_screen 'ACTIONS ON ALPHA' && keys -l v
until_screen '● .*alpha'
eq "right arrow, then v, selects the lane" "$(row alpha | grep -c '●')" 1
lane lab:alpha idle # alpha leaves "who waits for you" for lab's lanes: rows re-sort under the selection
sleep 1.6
eq "the selection follows the lane when rows re-sort" "$(row alpha | grep -c '●') $(row gamma | grep -c '●')" "1 0"
keys -l del
until_screen 'not shown' && eq "selected lanes the search hides are counted" "$(screen | grep -c '1 not shown')" 1
esc
eq "esc empties the search first, the selection stays" "$(screen | grep -c '1 selected')" 1
esc
eq "then the selection" "$(screen | grep -c 'selected')" 0

keys -l alpha; keys Right; keys -l v; keys -l beta; keys C-v
until_screen '● ○ beta' && eq "ctrl-v selects the lane mid-search, and the search stays" "$(screen | grep -c '❯ beta') $(row beta | grep -c '●')" "1 1"
esc
keys -l gamma; keys Right
until_screen 'ACTIONS ON GAMMA' && keys -l m
until_screen 'MOVE 2 LANES TO' && keys -l parked
until_screen 'New workspace «parked»' && keys Enter
until_screen 'moved to parked'
eq "move takes exactly the selection" "$($B list-windows -t '=parked' -F '#W' | sort | tr '\n' ' ')" "alpha beta "
eq "and leaves the rest where it was" "$($B list-windows -t '=lab' -F '#W' | tr '\n' ' ')" "gamma "
eq "and clears the selection" "$(screen | grep -c 'selected')" 0

keys -l gamma; keys C-r # ctrl+letter acts mid-search
until_screen 'rename tab ❯ gamma'
$B send-keys -t ui BSpace BSpace BSpace; sleep 0.6; keys -l m2; keys Enter
until_screen 'tab renamed: gam2'
eq "r renames the tab" "$($B list-windows -t '=lab' -F '#W')" gam2
keys -l parked
until_screen '▣ parked'
n=0; while ! screen | grep -q '▌.*▣ parked' && [ $n -lt 6 ]; do keys C-n; n=$((n + 1)); done
until_screen '▌.*▣ parked' && keys Right
until_screen 'ACTIONS ON PARKED' && keys -l r
until_screen 'rename workspace ❯ parked'
$B send-keys -t ui BSpace BSpace BSpace BSpace BSpace BSpace; sleep 0.6; keys -l later; keys Enter
until_screen 'workspace renamed: later'
eq "r on a workspace renames it" "$($B has-session -t '=later' 2>/dev/null && echo later)" later
keys -l undo
until_screen 'Undo the last move (2 tabs back)' && keys Enter
until_screen 'moved back'
eq "u puts the tabs of the last move back" "$($B list-windows -t '=lab' -F '#W' | sort | tr '\n' ' ')" "alpha beta gam2 "
keys -l up
until_screen 'UP A WORKSPACE' && eq "«up» lists the recipes, with how much of each is up" "$(screen | grep -c 'demo .*uplab · 2 tabs · down')" 1
esc
keys -l 'rename del'
until_screen '❯ rename del▏' && until_screen '▌.*Rename tab · delta' &&
  eq "actions are searchable: «rename del» offers renaming delta first" "$(screen | grep '▌' | grep -c 'Rename tab · delta')" 1
esc
D=$($B display -p -t oss:delta '#{pane_id}')
keys -l delta; keys Right; keys -l x
until_screen 'close DELTA' && keys -l y
sleep 0.5
eq "x closes the lane, once you say y" "$($B display -p -t "$D" '#{pane_id}' 2>/dev/null | grep -c .)" 0

# A selection takes the group actions: two lanes picked, ctrl-x closes both after a y.
$B new-window -d -t lab -n eps \; new-window -d -t lab -n zet; lane lab:eps idle; lane lab:zet idle; sleep 1.4
keys -l 'select idle'
until_screen 'Select every idle lane' && eq "«select idle» offers to select every idle lane" "$(screen | grep '▌' | grep -c 'Select every idle lane')" 1
esc
keys -l eps; keys C-v; esc; keys -l zet; keys C-v; esc
keys C-x
until_screen 'close 2 lanes' && keys -l y
until_screen '2 lanes closed'
eq "ctrl-x with two lanes selected closes both, once you say y" "$($B list-windows -t '=lab' -F '#W' | grep -c 'eps\|zet') $(screen | grep -c selected)" "0 0"

# Opened from a lane, the dashboard starts on it; M moves it and takes you along, closing the dashboard.
G=$($B display -p -t lab:gam2 '#{pane_id}')
$B new-session -d -s ui2 -x 150 -y 45 "env TERM=xterm-256color PITWALL_FROM=$G '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
i=0; until $B capture-pane -p -t ui2 | grep -q 'gam2' || [ $i -ge 40 ]; do sleep 0.1; i=$((i + 1)); done; sleep 0.3
eq "opened from a lane, the dashboard starts on it" "$($B capture-pane -p -t ui2 | grep '▌' | grep -c gam2)" 1
$B send-keys -t ui2 Right; sleep 0.4; $B send-keys -t ui2 M; sleep 0.5; $B send-keys -t ui2 -l followed; sleep 0.3; $B send-keys -t ui2 Enter
i=0; while $B has-session -t '=ui2' 2>/dev/null && [ $i -lt 40 ]; do sleep 0.1; i=$((i + 1)); done
eq "M moves the lane and closes the dashboard" "$($B display -p -t "$G" '#{session_name}') $($B has-session -t '=ui2' 2>/dev/null && echo open || echo closed)" "followed closed"
esc
eq "esc with nothing left to undo closes the dashboard" "$($B has-session -t '=ui' 2>/dev/null && echo open || echo closed)" closed

# The shortcut and the palette both use the dashboard. Only the chosen saved session starts.
eq "prefix R opens the dashboard in restore mode" "$($B list-keys -T prefix | awk '$4 == "R" && /pitwall-dash.*--restore/ { n++ } END { print n+0 }')" 1
RECOVERY_STATE=$(mktemp -d); ISOLATED="$ISOLATED $RECOVERY_STATE"
$B set-environment -g XDG_STATE_HOME "$RECOVERY_STATE"
mkdir -p "$RECOVERY_STATE/pitwall/lanes"
SAVED_REPO="$RECOVERY_STATE/saved project"
git init -q -b rescue-main "$SAVED_REPO"
printf 'claude\ts-saved-a\t%s\trescue\t0\talpha\t0\t1\t%s\n' "$SAVED_REPO" "$now" >"$RECOVERY_STATE/pitwall/lanes/s-saved-a"
printf 'codex\ts-saved-b\t/tmp\trescue\t1\tbeta\t0\t1\t%s\n' "$now" >"$RECOVERY_STATE/pitwall/lanes/s-saved-b"
EXISTING=$($B new-session -d -s rescue -n alpha -P -F '#{pane_id}')
$B set -g @pitwall-resume-claude 'echo resumed {id}'
$B new-session -d -s ui -x 150 -y 45 "env TERM=xterm-256color '$BASH_BIN' '$ROOT/bin/pitwall-dash' --restore"
until_screen '▌.*rescue/alpha'
until_screen 'current branch *rescue-main'
keys -l alpha
until_screen 'rescue/beta' absent
keys Enter
until_screen 'yes, restore RESCUE/ALPHA'
eq "opening restore confirmation creates no pane" "$($B list-panes -s -t '=rescue' -F '#{pane_id} #{@pitwall_session}')" "$EXISTING "
printf 'claude\ts-saved-a\t/tmp\trescue\t0\talpha\t0\t1\t%s\n' "$now" >"$RECOVERY_STATE/pitwall/lanes/s-saved-a"
keys -l y
until_screen 'saved lane changed or is already running'
eq "confirming a stale saved lane leaves the workspace alone" \
  "$($B list-panes -s -t '=rescue' -F '#{pane_id} #{@pitwall_session}')" "$EXISTING "
until_screen '▌.*rescue/alpha'
until_screen 'rescue/beta' absent
until_screen 'folder */tmp'
keys Enter; keys y
until_screen 'resume requested'
eq "only the highlighted saved lane starts" "$($B list-panes -s -t '=rescue' -F '#{@pitwall_session}' | awk 'NF') $($B show -gqv @pitwall_restorable)" "s-saved-a 1"
eq "restoring one lane leaves the existing pane alone" "$($B display -p -t "$EXISTING" '#{@pitwall_session}' | awk 'NF') $($B list-panes -t '=rescue:alpha' | wc -l | tr -d ' ')" " 2"
until_screen 'No recoverable lane matches'
keys -l missing
esc
until_screen 'rescue/beta'
esc
until_screen 'WORKSPACES'
keys -l restore
until_screen '▌.*Find a recoverable lane'
keys Enter
until_screen 'rescue/beta'

printf 'claude\ts-older-a\t%s\trescue\t0\talpha\t0\t1\t%s\n' "$SAVED_REPO" "$((now - 60))" >"$RECOVERY_STATE/pitwall/lanes/s-older-a"
esc
until_screen 'WORKSPACES'
keys -l archive
until_screen '▌.*Find a saved agent'
keys Enter
until_screen 'SAVED AGENTS'
keys -l s-older-a
until_screen 'session ID *s-older-a'
keys Enter
until_screen 'yes, restore RESCUE/ALPHA'
keys y
until_screen 'resume requested'
older_tab=$($B list-panes -a -f '#{==:#{@pitwall_session},s-older-a}' -F '#{window_id}')
eq "archive resumes a superseded agent in a separate tab" "$($B display -p -t "$older_tab" '#{window_panes}') $($B display -p -t "$EXISTING" '#{window_panes}')" '1 2'
esc
esc

mkdir -p "$RECOVERY_STATE/personal project/nested" "$RECOVERY_STATE/personal project-other" "$RECOVERY_STATE/dotfiles"
$B new-session -d -s scope -n personal -c "$RECOVERY_STATE/personal project/nested"
$B new-window -d -t '=scope:' -n outsider -c "$RECOVERY_STATE/personal project-other"
$B new-window -d -t '=scope:' -n dotfiles -c "$RECOVERY_STATE/dotfiles"
$B new-session -d -s scope-neighbor -n neighbor -c "$RECOVERY_STATE/personal project"
lane scope:personal idle; lane scope:outsider asking; lane scope:dotfiles idle; lane scope-neighbor:neighbor done
SCOPE_SOCKET=$($B display -p '#{socket_path}')
scoped_pitwall() { TMUX="$SCOPE_SOCKET,0,0" XDG_STATE_HOME="$RECOVERY_STATE" "$ROOT/bin/pitwall" "$@"; }
eq "scope intersects an exact workspace and approved directory roots" \
  "$(scoped_pitwall ls --workspace scope --root "$RECOVERY_STATE/personal project" --root "$RECOVERY_STATE/dotfiles" --json |
    python3 -c 'import json,sys; rows=json.load(sys.stdin); assert all(row["session"] == "scope" and row["ref"] == row["id"] for row in rows); print(" ".join(sorted(row["window"] for row in rows)))')" \
  "dotfiles personal"
eq "a missing workspace never falls back to a prefix or the global list" \
  "$(scoped_pitwall ls --workspace scop --json >/dev/null 2>&1 && echo leaked || echo refused)" refused
empty_output=$(scoped_pitwall ls --workspace scope --root "$SAVED_REPO" --json)
eq "a loaded workspace with no matches returns an empty list successfully" "$? $empty_output" '0 []'

# The island acts from outside tmux, by pane id on the server it observed.
platform="$RECOVERY_STATE/island-platform"
mkdir -p "$platform"
printf '%s\n' '#!/bin/sh' 'echo Linux' >"$platform/uname"
printf '%s\n' '#!/bin/sh' 'echo 13.6' >"$platform/sw_vers"
chmod +x "$platform/uname" "$platform/sw_vers"
eq "Island rejects Linux before looking for Swift" \
  "$(PATH="$platform:$PATH" "$ROOT/bin/pitwall" island --check 2>&1)" 'pitwall island: requires macOS 14 or newer.'
printf '%s\n' '#!/bin/sh' 'echo Darwin' >"$platform/uname"
eq "Island rejects an older macOS before looking for Swift" \
  "$(PATH="$platform:$PATH" "$ROOT/bin/pitwall" island --check 2>&1)" 'pitwall island: requires macOS 14 or newer (found 13.6).'
ISLAND_TARGET=$($B display -p -t '=scope:personal' '#{pane_id}')
ISLAND_SERVER=$($B display -p '#{pid}:#{start_time}')
$B set -p -t '=scope:outsider' @pitwall_question "$(printf 'Check "preview"\r before opening')"
eq "the JSON snapshot includes its generation and decodes questions with control characters" \
  "$(scoped_pitwall ls --json | python3 -c 'import json,sys;r=json.load(sys.stdin);print(next(x for x in r if x["window"]=="outsider" and x["question"].startswith("Check"))["server"])')" \
  "$ISLAND_SERVER"
eq "desktop restore refuses a stale tmux generation before opening anything" \
  "$(scoped_pitwall restore --one s-saved-b --server '1:1' 2>&1) $($B list-panes -a -F '#{@pitwall_session}' | grep -c s-saved-b)" \
  'The tmux server changed or is unavailable. Refresh before resuming. 0'
eq "desktop recovery listing refuses a stale tmux generation" \
  "$(scoped_pitwall restore --list --server '1:1' 2>&1)" \
  'The tmux server changed or is unavailable. Refresh before resuming.'
scoped_pitwall _island-feature island-open
( export PITWALL_FEATURE_USAGE=off; scoped_pitwall _island-feature island-open )
$B set -g @pitwall-feature-usage off
scoped_pitwall _island-feature island-open
$B set -gu @pitwall-feature-usage
eq "Island counts explicit events and honors both telemetry opt-outs" \
  "$(scoped_pitwall features | awk '$1 == "island-open" {print $NF}')" 1
printf '%s\n' '#!/bin/sh' 'echo off' >"$platform/tmux"
chmod +x "$platform/tmux"
( unset TMUX; PATH="$platform:$PATH" XDG_STATE_HOME="$RECOVERY_STATE" PITWALL_FROM_ISLAND=1 "$ROOT/bin/pitwall" _feature visit-lane )
eq "Island backend actions honor tmux telemetry settings outside an attached shell" \
  "$(scoped_pitwall features | awk '$1 == "visit-lane" {print $NF}')" 0
eq "Island rejects feature payloads that could contain user data" \
  "$(scoped_pitwall _island-feature 'secret search' >/dev/null 2>&1 && echo accepted || echo refused)" refused
eq "island navigation needs an attached terminal" \
  "$(scoped_pitwall go --pane "$ISLAND_TARGET" "$ISLAND_SERVER" 2>&1)" 'Attach a terminal to this tmux server first.'
I="tmux -L pitwall-island-client-$$"
$I -f /dev/null new-session -d -s observer "unset TMUX; TERM=xterm-256color exec $B attach -t '=scope-neighbor'"
i=0
while [ -z "$($B list-clients -F '#{client_pid}')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "a stale island server identity cannot change the active pane" \
  "$(scoped_pitwall go --pane "$ISLAND_TARGET" '1:1' 2>&1) $($B list-clients -F '#{client_session}')" \
  'This lane or its terminal is no longer available. scope-neighbor'
island_binding=$($B display -p -t "$ISLAND_TARGET" '#{pid}:#{start_time}/#{pane_id}/#{pane_pid}/#{@pitwall_harness}/#{@pitwall_session}')
original_island_session=$($B display -p -t "$ISLAND_TARGET" '#{@pitwall_session}')
$B set -p -t "$ISLAND_TARGET" @pitwall_session replacement
eq "Island refuses the same pane after it changes conversation"   "$(scoped_pitwall go --pane "$ISLAND_TARGET" "$ISLAND_SERVER" "$island_binding" 2>&1) $($B list-clients -F '#{client_session}')"   'This lane or its terminal is no longer available. scope-neighbor'
$B set -p -t "$ISLAND_TARGET" @pitwall_session "$original_island_session"
island_pid=$(scoped_pitwall go --pane "$ISLAND_TARGET" "$ISLAND_SERVER" "$island_binding")
eq "the island selects the exact pane and returns its terminal process" \
  "$($B list-clients -F '#{client_pid}:#{pane_id}')" "$island_pid:$ISLAND_TARGET"
island_tab=$($B new-window -dP -F '#{session_id}:#{window_id}' -t '=scope-neighbor:' -n 'shell; daily')
eq "a desktop tab target keeps the intended workspace and tab" \
  "$(scoped_pitwall go --tab "$island_tab" "$ISLAND_SERVER") $($B list-clients -F '#{session_id}:#{window_id}')" \
  "$island_pid $island_tab"
eq "an unlinked desktop tab cannot fall back to another workspace" \
  "$(scoped_pitwall go --tab "${island_tab%%:*}:${island_tab#*:}0" "$ISLAND_SERVER" 2>&1) $($B list-clients -F '#{session_id}:#{window_id}')" \
  "This tab or its terminal is no longer available. $island_tab"
outside=$($B display -p -t '=scope:outsider' '#{pane_id}')
eq "desktop next starts from the attached client's current pane" \
  "$(scoped_pitwall go --next "$ISLAND_SERVER") $($B list-clients -F '#{pane_id}')" "$island_pid $outside"
$I new-window -d "unset TMUX; TERM=xterm-256color exec $B attach -t '=scope-neighbor'"
i=0
while [ "$($B list-clients -F '#{client_pid}' | wc -l)" -lt 2 ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "the island asks for an unambiguous attached terminal" \
  "$(scoped_pitwall go --pane "$ISLAND_TARGET" "$ISLAND_SERVER" 2>&1)" \
  'More than one terminal is attached. Open the lane from Pitwall in tmux.'
$I kill-server
$B kill-server

# --- feature preview: Settings, opt-in routing and session labels ---------------------------------------------
B="tmux -L pitwall-preview-$$"
$B -f /dev/null new-session -d -s project -n home
$B set-environment -g XDG_CONFIG_HOME "$XDG_CONFIG_HOME" \; set-environment -g XDG_STATE_HOME "$XDG_STATE_HOME" \; set-environment -g XDG_DATA_HOME "$XDG_DATA_HOME"
$B set -g @pitwall-quota off
$B run-shell "'$ROOT/pitwall.tmux'"
PSOCK=$($B display -p '#{socket_path}')
preview_cli() { TMUX="$PSOCK,0,0" "$ROOT/bin/pitwall" "$@"; }
PREVIEW_PANE=$($B new-window -dP -F '#{pane_id}' -t project: -n review-build 'sleep 300')
PREVIEW_WIN=$($B display -p -t "$PREVIEW_PANE" '#{window_id}')
preview_hook() {
  printf '{"session_id":"preview-session","cwd":"%s"}\n' "$ROOT" |
    TMUX="$PSOCK,0,0" TMUX_PANE="$PREVIEW_PANE" "$ROOT/bin/pitwall-hook" "$1" claude
}
preview_ws() { $B display -p -t "$PREVIEW_PANE" '#{session_name}'; }
until_workspace() {
  i=0
  while [ "$(preview_ws)" != "$1" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
}
preview_hook UserPromptSubmit
preview_cli up --save project >/dev/null
preview_cli settings grouping workspace
eq "the default Idle timeout is 15 minutes" "$(preview_cli settings idle-after)" 900
preview_cli settings idle-after 0
eq "the Settings catalogue covers every documented scalar tmux option" "$(awk -F '\t' '
  NR == FNR { available[$1] = 1; next }
  /^\| `@pitwall-/ {
    gsub(/`/, ""); count = split($2, names, " · "); stem = ""
    for (i = 1; i <= count; i++) {
      sub(/^ +/, "", names[i]); sub(/ +$/, "", names[i])
      if (names[i] ~ /^@pitwall-/) { sub(/^@pitwall-/, "", names[i]); stem = names[i]; sub(/-[^-]+$/, "", stem) }
      else names[i] = stem names[i]
      if (names[i] == "resume-<agent>") names[i] = "resume-custom"
      if (!available[names[i]]) print names[i]
    }
  }
' "$ROOT/lib/pitwall-settings.tsv" "$ROOT/README.md")" ''
$B set -g 'status-format[0]' 'fixture status' \; set -g 'status-format[1]' 'secondary' \; setw -g pane-border-format 'fixture pane'
preview_cli settings key-dashboard F12
eq "changing a shortcut replaces the old Pitwall binding" "$($B list-keys -T prefix | awk '$0 ~ /pitwall-dash/ && $4 ~ /^(Space|F12)$/ {print $4}')" 'F12'
eq "a shortcut cannot take a prefix key already in use" "$(preview_cli settings key-dashboard d >/dev/null 2>&1; echo "$?")" 1
preview_cli settings key-dashboard Space
preview_cli settings resume-fixture 'fixture --resume {id}'
eq "a custom resume template substitutes the session id" "$(preview_cli _resume-cmd fixture saved-id)" 'fixture --resume saved-id'
preview_cli settings resume-fixture -
eq "removing a custom command removes its override" "$($B show -gqv @pitwall-resume-fixture)" ''
preview_cli _route
eq "Automanaged is off until enabled" "$(preview_ws)" project
$B new-session -d -s idle -n user-shell
# A tab routed by the earlier preview keeps its origin when it joins the shared workspace.
$B new-session -d -s jin-working -n legacy 'sleep 300'
LEGACY=$($B display -p -t jin-working: '#{pane_id}')
lane "$LEGACY" working
$B set -p -t "$LEGACY" @pitwall_session legacy-preview \; set -w -t "$LEGACY" @pitwall_managed_origin jin \
  \; set -w -t "$LEGACY" @pitwall_managed_index 3 \; set -t jin-working @pitwall_managed_workspace jin
$B new-session -d -s ui -x 72 -y 24 "env TERM=xterm-256color '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
until_screen 'Lanes.*Settings.*Plugins'
keys Tab
until_screen 'Settings · find a setting'
until_screen '^▌.*Dashboard'
keys Down; keys Enter
until_screen 'Settings · Appearance'
until_screen 'Status layout  *Inline'
esc
until_screen '^▌.*Appearance'
keys -l 'unknown-preference'
until_screen 'No matching settings'
esc
keys -l 'group'
until_screen 'Group lanes  *Workspace'
keys Enter
until_screen 'Workspace  *Current · Default'
keys Down
until_screen 'Workspace → State'
esc
until_screen '❯ group'
eq "cancel preserves the grouping and restores the filtered cursor" "$(screen | grep -c '^▌.*Group lanes .*Workspace') $($B show -gqv @pitwall_dash_group)" '1 workspace'
keys Enter
until_screen 'CHOOSE A VALUE'
keys Down; keys Enter
until_screen 'Saved · Group lanes · State'
eq "save persists grouping and updates tmux" "$(cat "$XDG_CONFIG_HOME/pitwall/settings/grouping") $($B show -gqv @pitwall_dash_group)" 'state state'
esc
keys -l 'status layout'
keys Enter; keys Down; keys Enter
until_screen 'Saved · Status layout · Tabs'
eq "the saved layout applies immediately" "$($B show -gv status-position)" top
keys Enter; keys Up; keys Enter
until_screen 'Saved · Status layout · Inline'
eq "switching back restores the existing theme" "$($B show -gv 'status-format[0]') $($B show -gv 'status-format[1]') $($B show -gwv pane-border-format)" 'fixture status secondary fixture pane'
esc
keys -l 'urgency threshold'
keys Enter; keys C-u; keys -l 'invalid'; keys Enter
until_screen 'Could not save this setting'
keys C-d; keys Home; keys Delete; keys Delete; keys Enter
until_screen 'Saved · Urgency threshold'
eq "editing a number moves the caret and accepts zero" "$(preview_cli settings urgent-after)" 0
preview_cli settings urgent-after 600
esc
keys -l 'feature preview'
until_screen '▌.*Automanaged  *Off'
keys Enter
until_screen 'Off  *Current · Default'
keys Down
until_screen 'Off → On'
mkdir "$XDG_CONFIG_HOME/pitwall/settings/automanaged"
keys Enter
until_screen 'Could not save this setting'
eq "a failed save leaves the preview off" "$($B show -gqv @pitwall_automanaged)" ''
rmdir "$XDG_CONFIG_HOME/pitwall/settings/automanaged"
keys Enter
until_screen 'Saved · Automanaged · On'
eq "the dashboard persists the feature preview setting" "$(cat "$XDG_CONFIG_HOME/pitwall/settings/automanaged")" on
$B resize-window -t ui -x 150 -y 45
until_screen '────────────────────────────────────────────────────────────────────────────────'
keys BTab
until_screen 'lanes · workspaces'
until_screen 'Planned' absent
until_workspace working
eq "enabling the preview routes an existing tab without enrollment" "$(preview_ws) $($B display -p -t "$PREVIEW_PANE" '#{window_id}')" "working $PREVIEW_WIN"
preview_cli _route
eq "managed workspace identities exist as soon as preview is enabled" \
  "$(preview_cli ws _rows | awk -F '\t' '$1 ~ /^(draft|monitoring|needs-you|pitwall-idle|review|working)$/ {print $1, $3}' | LC_ALL=C sort | paste -sd ' ' -)" \
  'draft 0 monitoring 0 needs-you 0 pitwall-idle 0 review 0 working 2'
eq "the workspace list hides empty managed slots and keeps the manual idle workspace" \
  "$(preview_cli ws ls | awk '$1 ~ /^(working|idle|draft|monitoring|needs-you|pitwall-idle|review)$/ {print $1}' | LC_ALL=C sort | paste -sd ' ' -)" 'idle working'
eq "a legacy tab joins the same shared workspace and keeps its origin" "$($B display -p -t "$LEGACY" '#{session_name} #{@pitwall_managed_origin} #{@pitwall_managed_index}')" "working jin 3$($B display -p -t "$LEGACY" '#{window_id}')"
eq "a routed tab still counts as up for its project's recipe" "$(preview_cli up --list --plain | awk -F '\t' '$1 == "project" { print $3, $4 }')" '1 1'
WATCH="tmux -L pitwall-preview-client-$$"
$B select-window -t "$PREVIEW_WIN"
$WATCH -f /dev/null new-session -d -x 100 -y 25 "unset TMUX; TERM=xterm-256color exec $B attach -t working"
i=0
while [ -z "$($B list-clients -F '#{client_name}')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
preview_hook PermissionRequest
preview_cli _route "$PREVIEW_WIN"
eq "a visible tab stays put when its agent starts asking" "$(preview_ws) $($B display -p -t "$PREVIEW_PANE" '#{E:@pitwall-state-fmt}')" 'working asking'
keys -l review-build
until_screen 'Moves to needs-you when you leave the tab'
until_screen 'review-build.*working → needs-you'
$B switch-client -c "$($B list-clients -F '#{client_name}')" -t project
until_workspace needs-you
eq "leaving the tab routes the approval to Needs you" "$(preview_ws)" needs-you
until_screen 'Workspace · needs-you'
until_screen 'Moves to needs-you' absent
esc
$WATCH kill-server
preview_hook Stop
until_workspace review
eq "an unread completion routes to Review" "$(preview_ws)" review
eq "the approval workspace stays reachable after its last agent leaves" \
  "$($B capture-pane -pt '=needs-you:' | grep -c 'No agent tabs in this workspace yet')" 1
preview_cli seen "$PREVIEW_WIN"
until_workspace pitwall-idle
eq "a name collision leaves the user's workspace untouched and keeps the original home for restore" \
  "$(preview_ws) $($B list-windows -t '=idle' -F '#{window_name}') $(cut -f4 "$XDG_STATE_HOME/pitwall/lanes/preview-session")" 'pitwall-idle user-shell project'

SECOND_PREVIEW=$($B new-window -dP -F '#{pane_id}' -t project: -n other-build 'sleep 300')
printf '{"session_id":"second-preview","cwd":"%s"}\n' "$ROOT" |
  TMUX="$PSOCK,0,0" TMUX_PANE="$SECOND_PREVIEW" "$ROOT/bin/pitwall-hook" UserPromptSubmit claude
i=0
while [ "$($B display -p -t "$SECOND_PREVIEW" '#{session_name}')" != working ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "new sessions automatically join the shared workspace" "$($B display -p -t "$SECOND_PREVIEW" '#{session_name}')" working
preview_cli _route
eq "routed tabs that shared a physical index keep separate restore positions" \
  "$(preview_cli saved | awk '/review-build|other-build/ && /project:/ {print $2}' | sort -u | wc -l | tr -d ' ')" 2
RESTORE="tmux -L pitwall-routed-restore-$$"
$RESTORE -f /dev/null new-session -d -s boot
$RESTORE set -g @pitwall-resume-claude 'printf "%s\\n" "{id}"'
RESTORE_SOCK=$($RESTORE display -p '#{socket_path}')
RESTORE_STATE=$XDG_STATE_HOME/routed-restore
mkdir -p "$RESTORE_STATE/pitwall/lanes"
cp "$XDG_STATE_HOME/pitwall/lanes/preview-session" "$XDG_STATE_HOME/pitwall/lanes/second-preview" "$RESTORE_STATE/pitwall/lanes/"
TMUX="$RESTORE_SOCK,0,0" XDG_STATE_HOME="$RESTORE_STATE" "$ROOT/bin/pitwall" restore >/dev/null
eq "both routed lanes come back in separate tabs on a new server" \
  "$($RESTORE list-panes -s -t project: -F '#{window_name} #{@pitwall_session}' | sort | paste -sd ' ' -)" \
  'other-build second-preview review-build preview-session'
$RESTORE kill-server
preview_cli _label add qa "$PREVIEW_PANE:claude:preview-session" "$SECOND_PREVIEW:claude:second-preview" >/dev/null
$B kill-session -t '=ui'
$B new-session -d -s ui -x 150 -y 45 "env TERM=xterm-256color PITWALL_FROM=$PREVIEW_PANE '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
until_screen 'Labels · qa'
eq "labels stay in the details, leaving the selected row clean" \
  "$(screen | awk -F '│' '$1 ~ /^▌.*review-build/ && $1 !~ / qa / { print "clean" }')" clean
keys -l 'label:qa state:idle'
until_screen '○ review-build'
until_screen 'other-build' absent
esc
keys -l 'select label:qa'
until_screen 'Select matching lanes (2)'
keys Enter
until_screen '2 selected'
keys Right; until_screen 'Add label to 2 lanes'; keys -l l
keys -l launch; keys Enter
until_screen 'Label launch added'
eq "a label action applies to the selected agent sessions" "$(grep -l '^launch$' "$XDG_STATE_HOME/pitwall/labels/"* | wc -l | tr -d ' ')" 2
keys -l 'label:launch state:working'
until_screen 'other-build'
until_screen '○ review-build' absent
esc
$B set -p -t "$SECOND_PREVIEW" @pitwall_session replacement
eq "labels stay with the original session when a pane is reused" "$(preview_cli _lanes | awk -F '\t' '$4 == "other-build" { print $17 }')" ''
$B set -p -t "$SECOND_PREVIEW" @pitwall_session second-preview
eq "a resumed agent gets its labels back" "$(preview_cli _lanes | awk -F '\t' '$4 == "other-build" { print $17 }')" 'launch qa'
mix=$($B split-window -dP -F '#{pane_id}' -t "$PREVIEW_PANE")
# Even a shell with leftover lane metadata keeps a mixed tab where it is.
lane "$mix" idle
$B set -p -t "$mix" @pitwall_session expired-preview
preview_hook UserPromptSubmit
preview_cli _route "$PREVIEW_WIN"
eq "Automanaged leaves a tab with a shell pane alone" "$(preview_ws)" pitwall-idle
$B kill-pane -t "$mix"
until_workspace working
eq "only agent panes remain and the tab routes automatically" "$(preview_ws)" working

result_shell=$($B new-window -dP -t '=working:' -F '#{pane_id}' -n completed-shell 'exec /bin/bash --noprofile --norc -i')
result_window=$($B display -p -t "$result_shell" '#{window_id}')
$B set -p -t "$result_shell" @pitwall_state done \; set -p -t "$result_shell" @pitwall_harness claude \
  \; set -p -t "$result_shell" @pitwall_session completed-shell
preview_cli _route "$result_window"
eq "a tracked result still routes to Review when its managed tab returns to a shell" \
  "$($B display -p -t "$result_shell" '#{@pitwall_managed_bucket} #{@pitwall_state} #{pane_current_command}')" 'review done bash'
preview_cli _restore-checkpoint
eq "a shell with a pending result is not checkpointed as a running agent" \
  "$(test ! -e "$XDG_STATE_HOME/pitwall/lanes/completed-shell" && echo absent)" absent
eq "routing between managed workspaces does not invent a project origin" \
  "$($B display -p -t "$result_shell" '#{@pitwall_managed_origin}')" ''
$B set -p -t "$result_shell" @pitwall_state working
preview_cli _route "$result_window"
eq "a tracked agent can return to Working even when tmux reports its shell wrapper" \
  "$($B display -p -t "$result_shell" '#{@pitwall_managed_bucket} #{@pitwall_state}')" 'working working'
$B set -p -t "$result_shell" @pitwall_state done
preview_cli _route "$result_window"
preview_cli seen "$result_window"
preview_cli _route "$result_window"
eq "acknowledging the shell result routes it to Idle" \
  "$($B display -p -t "$result_shell" '#{@pitwall_managed_bucket} #{@pitwall_state} #{@pitwall_reviewed}')" 'idle idle 1'
$B kill-window -t "$result_window"

ordinary_shell=$($B new-window -dP -t project: -F '#{pane_id}' -n ordinary-shell 'exec /bin/sh -i')
ordinary_window=$($B display -p -t "$ordinary_shell" '#{window_id}')
$B set -p -t "$ordinary_shell" @pitwall_state done \; set -p -t "$ordinary_shell" @pitwall_harness claude \
  \; set -p -t "$ordinary_shell" @pitwall_session old-shell-session
preview_cli _route "$ordinary_window"
eq "a shell in a project workspace stays where it is even with old result metadata" \
  "$($B display -p -t "$ordinary_shell" '#{session_name} #{@pitwall_state}')" 'project done'
$B kill-window -t "$ordinary_window"

mkdir -p "$XDG_CONFIG_HOME/pitwall/up"
printf 'workspace = "preview-recipe"\n[[tab]]\nname = "readme"\n' >"$XDG_CONFIG_HOME/pitwall/up/preview-recipe.toml"
preview_cli plan add preview-recipe >/dev/null
eq "a recipe stays queued without opening its workspace" "$(preview_cli plan list) $($B has-session -t '=preview-recipe' 2>/dev/null; echo "$?")" 'preview-recipe 1'
preview_cli plan start preview-recipe >/dev/null
eq "starting the planned recipe opens it and clears its queue entry" "$($B display -p -t preview-recipe:readme '#{window_name}') $(preview_cli plan list)" 'readme '
eq "starting a plan keeps the saved recipe" "$(grep -c '^workspace' "$XDG_CONFIG_HOME/pitwall/up/preview-recipe.toml")" 1
printf 'name = "Recipe with spaces"\nworkspace = "project"\n[[tab]]\nname = "fails-to-open"\nrun = "echo fixture-should-never-run"\n' >"$XDG_CONFIG_HOME/pitwall/up/spaced.toml"
preview_cli plan add 'Recipe with spaces' >/dev/null
mkdir -p "$XDG_CONFIG_HOME/tmux-failure"
cat >"$XDG_CONFIG_HOME/tmux-failure/tmux" <<SH
#!/bin/sh
[ "\$1" != new-window ] || exit 1
exec '$(command -v tmux)' "\$@"
SH
chmod +x "$XDG_CONFIG_HOME/tmux-failure/tmux"
plan_exit=0
(PATH="$XDG_CONFIG_HOME/tmux-failure:$PATH" preview_cli plan start 'Recipe with spaces') >/dev/null 2>&1 || plan_exit=$?
eq "a failed window creation preserves the plan and types nothing in the existing pane" \
  "$plan_exit $(preview_cli plan list) $($B capture-pane -pt project:home | grep -c 'fixture-should-never-run')" '1 Recipe with spaces 0'
preview_cli plan drop 'Recipe with spaces'

cat >"$XDG_STATE_HOME/native-input.py" <<'PY'
import os
import tty

tty.setraw(0)

def draw(text):
    print("\033[3;1H\033[J› " + text, end="", flush=True)

placeholder = "\033[2mWrite a prompt\033[0m"
print("› Previously submitted text\033[2;1H  Previous output", end="", flush=True)
draw(placeholder)
while key := os.read(0, 1):
    draw(placeholder if key == b"c" else "Fixture first line\r\n  continuation with the cursor")
PY
preview_cli settings idle-after 3
INPUT=$($B new-window -dP -F '#{pane_id}' -t project: -n native-input "exec python3 '$XDG_STATE_HOME/native-input.py'")
$B set -p -t "$INPUT" @pitwall_state idle \; set -p -t "$INPUT" @pitwall_session native-input \; set -p -t "$INPUT" @pitwall_harness codex
input_workspace() { $B display -p -t "$INPUT" '#{session_name}'; }
# The draft probe needs the fixture's prompt, which may appear after new-window returns.
i=0
until $B capture-pane -pt "$INPUT" | grep -q 'Write a prompt' || [ "$i" -ge 40 ]; do sleep .1; i=$((i + 1)); done
preview_cli _route
eq "a quiet tab waits in Review before the Idle timeout" "$(input_workspace)" review
i=0
while [ "$(input_workspace)" != pitwall-idle ] && [ "$i" -lt 65 ]; do sleep .1; i=$((i + 1)); done
eq "a dim placeholder stays out of Draft and the timer moves the quiet tab to Idle" "$(input_workspace)" pitwall-idle
$B select-window -t "$INPUT"
$WATCH -f /dev/null new-session -d -x 100 -y 25 "unset TMUX; TERM=xterm-256color exec $B attach -t pitwall-idle"
i=0
while [ -z "$($B list-clients -F '#{client_name}')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
$B send-keys -t "$INPUT" -l d
sleep .3
preview_cli _route
eq "typing a draft leaves a visible tab in place" "$(input_workspace)" pitwall-idle
$B switch-client -c "$($B list-clients -F '#{client_name}')" -t project
i=0
while [ "$(input_workspace)" != draft ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "leaving unsent terminal text routes to Draft with the cursor on a continuation line" "$(input_workspace)" draft
$WATCH kill-server
preview_cli settings color-draft '#563d7c'
eq "the configurable colour reaches the Draft badge" "$($B display -p -t "$INPUT" '#{E:@pitwall-glyph}' | grep -c 'bg=#563d7c.*Draft')" 1
preview_cli settings layout tabs
preview_cli settings color-working '#ffff00'
eq "the Tabs layout labels the Draft workspace once" "$($B display -p -t "$INPUT" '#{E:@pitwall-glyph}')" ''
eq "working uses its configured accent with readable text" \
  "$($B display -p -t "$INPUT" '#{E:@pitwall-tabs-fmt}' | grep -c 'fg=#000000 bg=#ffff00]working')" 1
eq "the bar prioritizes Working then Draft and hides empty managed spaces" \
  "$($B display -p -t "$INPUT" '#{E:@pitwall-tabs-fmt}' | grep -c ']working.*]draft') $($B display -p -t "$INPUT" '#{E:@pitwall-tabs-fmt}' | grep -cE '](needs-you|monitoring)')" '1 0'
INPUT_WIN=$($B display -p -t "$INPUT" '#{window_id}')
SPLIT=$($B split-window -dP -F '#{pane_id}' -t "$INPUT" 'sleep 300')
$B set -p -t "$SPLIT" @pitwall_session priority-result \; set -p -t "$SPLIT" @pitwall_state done
$B set -p -t "$INPUT" @pitwall_monitors 1
preview_cli _route "$INPUT_WIN"
eq "monitoring outranks an unread completion and unsent input in a split tab" "$(input_workspace)" monitoring
$B set -pu -t "$INPUT" @pitwall_monitors
preview_cli _route "$INPUT_WIN"
eq "an unread completion outranks unsent input in another pane" "$(input_workspace)" review
$B kill-pane -t "$SPLIT"
preview_cli _route "$INPUT_WIN"
eq "the draft returns to Draft with the same window ID when higher-priority signals clear" \
  "$(input_workspace) $($B display -p -t "$INPUT" '#{window_id}')" "draft $INPUT_WIN"

ORDER_FIXTURES=''
for bucket in needs-you monitoring review idle; do
  target=project
  [ "$bucket" != idle ] || target=pitwall-idle
  pane=$($B new-window -dP -t "$target:" -F '#{pane_id}' -n "order-$bucket" 'sleep 300')
  ORDER_FIXTURES="$ORDER_FIXTURES $pane"
  case $bucket in
    needs-you) lane "$pane" asking ;;
    monitoring) lane "$pane" done; $B set -p -t "$pane" @pitwall_monitors 1 ;;
    review) lane "$pane" done ;;
    idle) lane "$pane" idle ;;
  esac
  $B set -p -t "$pane" @pitwall_session "priority-$bucket"
  preview_cli _route "$($B display -p -t "$pane" '#{window_id}')"
done
priority='needs-you working monitoring review draft idle'
order=$($B display -p -t "$INPUT" '#{E:@pitwall-workspace-order}')
eq "keyboard workspace cycling follows the same priority as routing" \
  "$($B list-sessions -F '#{session_id} #{@pitwall_managed_bucket}' | awk -v order="$order" 'NF == 2 { name[$1] = $2 } END { n = split(order, ids, " "); for (i = 1; i <= n; i++) if (ids[i] in name) print name[ids[i]] }' | paste -sd ' ' -)" "$priority"
eq "CLI workspaces follow the priority, including the managed Idle alias" \
  "$(preview_cli ws ls | awk '$1 ~ /^(needs-you|working|monitoring|review|draft|pitwall-idle)$/ { sub(/^pitwall-/, "", $1); print $1 }' | paste -sd ' ' -)" "$priority"
eq "the tab strip uses the same priority" \
  "$($B display -p -t "$INPUT" '#{E:@pitwall-tabs-fmt}' | grep -c ']needs-you.*]working.*]monitoring.*]review.*]draft.*]pitwall-idle')" 1
$B kill-session -t '=ui'
$B new-session -d -s ui -x 150 -y 45 "env TERM=xterm-256color PITWALL_FROM=$INPUT '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
until_screen 'DRAFTS'
until_screen '^  Workspaces · needs-you · working · monitoring · review · draft · pitwall-idle'
dashboard_priority() {
  screen | awk -F '│' '{ sub(/^ +/, "", $1); sub(/ +$/, "", $1) } $1 ~ /^(WAITING FOR YOU|WORKING|MONITORING|REVIEW|DRAFTS|IDLE|PITWALL-IDLE)$/ { print $1 }' | paste -sd ' ' -
}
eq "grouping by state uses the workspace priority" "$(dashboard_priority)" 'WAITING FOR YOU WORKING MONITORING REVIEW DRAFTS IDLE'
eq "a monitored result is visibly unread in the dashboard" "$(screen | grep -c '✓ order-monitoring .*unread · monitoring')" 1

draft_row=$(screen | awk '{ sub(/│.*/, "") } /^ +DRAFTS / { section = "drafts" } /native-input/ && section == "drafts" { print; exit }')
eq "the Drafts heading replaces the repeated row badge" "$(printf '%s\n' "$draft_row" | grep -c '^▌.*native-input .*codex')" 1
eq "the Drafts row omits repeated draft metadata" "$(printf '%s\n' "$draft_row" | grep -ci draft)" 0
keys C-f
until_screen 'lanes by workspace'
until_screen 'DRAFTS'
eq "Drafts appear once when grouping by workspace" "$(screen | grep -c '▌.*native-input')" 1
eq "grouping by workspace uses the same priority and keeps the real workspace name" \
  "$(dashboard_priority)" 'WAITING FOR YOU WORKING MONITORING REVIEW DRAFTS PITWALL-IDLE'
keys -l workspaces
until_screen '▣ pitwall-idle'
eq "typing workspaces shows the complete navigable workspace list" \
  "$(screen | awk -F '│' '/▣/ { sub(/^.*▣ /, "", $1); print $1 }' | awk '$1 ~ /^(needs-you|working|monitoring|review|draft|pitwall-idle)$/ { sub(/^pitwall-/, "", $1); print $1 }' | paste -sd ' ' -)" "$priority"
esc
keys -l state:monitoring
until_screen 'order-monitoring'
until_screen 'order-review' absent
esc
keys F2
until_screen '❯ state:done▏'
eq "Unread includes both ordinary and monitored results" "$(screen | grep -cE '✓ order-(monitoring|review) ')" 2
esc
for pane in $ORDER_FIXTURES; do $B kill-window -t "$pane"; done
$B send-keys -t "$INPUT" -l c
i=0
while ! $B capture-pane -pt "$INPUT" | grep -q 'Write a prompt' && [ "$i" -lt 30 ]; do sleep .1; i=$((i + 1)); done
preview_cli _route
eq "clearing the input returns to Review for the configured quiet period" "$(input_workspace)" review
eq "empty Draft retains its slot and leaves the workspace cycle" \
  "$(preview_cli ws _rows | awk -F '\t' '$1 == "draft" {print $3}') $($B display -p -t "$INPUT" '#{E:@pitwall-workspace-order}' | tr ' ' '\n' | grep -Fxc "$($B display -p -t '=draft:' '#{session_id}')")" '0 0'
keys -l draft
until_screen '❯ draft'
until_screen '▣ draft' absent
$B kill-session -t '=draft'
i=0
while [ "$($B display -p -t '=draft:' '#{@pitwall_managed_bucket}' 2>/dev/null)" != draft ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "closing an empty managed workspace brings back its slot" "$($B display -p -t '=draft:' '#{@pitwall_managed_bucket}')" draft
preview_hook PermissionRequest
until_workspace needs-you
$WATCH -f /dev/null new-session -d -x 140 -y 25 "unset TMUX; TERM=xterm-256color exec $B attach -t needs-you"
i=0
while [ -z "$($B list-clients -F '#{client_name}')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
bar=$($B list-clients -F '#{E:@pitwall-tabs-fmt}')
eq "Needs you appears first with a distinct selected tab in the same accent" \
  "$(printf '%s\n' "$bar" | grep -c ']needs-you.*#\[norange\] #\[range=window|.*revie.*]working')" 1
eq "the selected tab underline contrasts with the workspace accent" \
  "$(printf '%s\n' "$bar" | grep -c ']needs-you.*bg=#684217 bold underscore us=#ffffff]')" 1
eq "Working stays expanded while Needs you is selected" \
  "$(printf '%s\n' "$bar" | grep -c ']working.*other')" 1
$B new-session -d -s bar-fixture -n first-sentinel 'sleep 300'
sentinel=$($B new-window -dP -t bar-fixture: -F '#{window_id}' -n second-sentinel 'sleep 300')
# tmux 3.7c overwrites the outer window list if title width starts another window loop.
eq "measuring a tab title does not replace the next window with a foreign window" \
  "$($B list-clients -F '#{S:#{W:#{window_id}:#{E:@pitwall-tab-width} }}' | tr ' ' '\n' | grep -c "^$sentinel:")" 1
$B kill-session -t '=bar-fixture'
$WATCH send-keys C-b ')'
i=0
while [ "$($B list-clients -F '#{session_name}')" != working ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "prefix right parenthesis advances to Working in bar order" "$($B list-clients -F '#{session_name}')" working
$WATCH send-keys C-b '('
i=0
while [ "$($B list-clients -F '#{session_name}')" != needs-you ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "prefix left parenthesis returns to Needs you in bar order" "$($B list-clients -F '#{session_name}')" needs-you
case $($B display -p '#{version}') in
  3.2* | 3.3*) ;;
  *)
  $B select-window -t "$LEGACY" \; set -g mouse on
  i=0
  while [ "$i" -lt 40 ]; do
    click_line=$($WATCH capture-pane -p -S 0 -E 0)
    case $click_line in *other*) break ;; esac
    sleep .1; i=$((i + 1))
  done
  click_column=$(printf '%s' "$click_line" | python3 -c 'import sys; print(sys.stdin.read().index("other") + 2)')
  $WATCH send-keys -l "$(printf '\033[<0;%s;1M\033[<0;%s;1m' "$click_column" "$click_column")"
  i=0
  while [ "$($B list-clients -F '#{pane_id}')" != "$SECOND_PREVIEW" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
  eq "clicking a pinned Working tab from another workspace selects that exact pane" \
    "$($B list-clients -F '#{session_name} #{pane_id}')" "working $SECOND_PREVIEW"
  eq "the clicked tab inherits its own workspace accent" \
    "$($B list-clients -F '#{E:@pitwall-tabs-fmt}' | grep -c 'bg=#ffff00 bold underscore us=#000000]')" 1
  $B set -p -t "$SECOND_PREVIEW" @pitwall_state idle \; set -p -t "$SECOND_PREVIEW" @pitwall_monitors 1
  preview_cli _route "$($B display -p -t "$SECOND_PREVIEW" '#{window_id}')"
  eq "a visible tab keeps its name and workspace while the watcher waits to move" \
    "$($B display -p -t "$SECOND_PREVIEW" '#{session_name} #{window_name}') $($B display -p -t "$SECOND_PREVIEW" '#{E:@pitwall-glyph-plain}' | grep -c Monitoring)" 'working other-build 0'
  eq "a pending watcher is not pinned as a Working tab from elsewhere" \
    "$($B display -p -t "$LEGACY" '#{E:@pitwall-tabs-away}' | grep -c 'other-build')" 0
  $B set -p -t "$SECOND_PREVIEW" @pitwall_state working \; set -pu -t "$SECOND_PREVIEW" @pitwall_monitors
  ;;
esac
$WATCH kill-server

ACTIVE=$($B new-window -dP -t project: -F '#{pane_id}' -n activity-fixture 'sleep 300')
PASSIVE=$($B split-window -dP -t "$ACTIVE" -F '#{pane_id}' 'sleep 300')
active_window=$($B display -p -t "$ACTIVE" '#{window_id}')
activity_hook() {
  printf '%s\n' "$3" | TMUX="$PSOCK,0,0" TMUX_PANE="$1" "$ROOT/bin/pitwall-hook" "$2" claude
}
activity_hook "$ACTIVE" UserPromptSubmit '{"session_id":"activity-turn"}'
activity_hook "$PASSIVE" UserPromptSubmit '{"session_id":"activity-watcher"}'
activity_hook "$PASSIVE" Stop '{"session_id":"activity-watcher","background_tasks":[{"type":"monitor","status":"running"}]}'
preview_cli _route "$active_window"
eq "working wins routing, keeps the original tab name and omits the passive label" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_state} #{window_name}') $($B display -p -t "$ACTIVE" '#{E:@pitwall-glyph-plain}' | grep -c Monitoring)" 'working done activity-fixture 0'
activity_hook "$ACTIVE" Stop '{"session_id":"activity-turn","background_tasks":[]}'
preview_cli _route "$active_window"
eq "a passive watcher moves to Monitoring with its completion still unread" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_state}')" 'monitoring done'
eq "the moved watcher window has a single workspace link" \
  "$($B list-windows -a -F '#{window_id}' | grep -Fxc "$active_window")" 1
preview_cli settings color-monitoring '#183e57'
eq "Monitoring uses its own pill colour and omits redundant tab text" \
  "$($B display -p -t "$ACTIVE" '#{E:@pitwall-tabs-fmt}' | grep -c 'bg=#183e57]monitoring.*◉1') $($B display -p -t "$ACTIVE" '#{E:@pitwall-glyph-plain}' | grep -c Monitoring)" '1 0'
activity_log="$XDG_STATE_HOME/monitor-events.jsonl"
$B set -p -t "$PASSIVE" @pitwall_transcript "$activity_log"
activity_hook "$PASSIVE" Stop '{"session_id":"activity-watcher","background_tasks":[{"id":"native-1","type":"monitor","status":"running"},{"id":"shell-1","type":"shell","status":"running","description":"Wait for a job","command":"./watch.sh"}]}'
cat >"$activity_log" <<'EOF'
{"type":"queue-operation","operation":"enqueue","sessionId":"wrong-session","content":"<task-notification>\n<task-id>shell-1</task-id>\n<status>killed</status>\n</task-notification>"}
{"type":"queue-operation","operation":"enqueue","sessionId":"activity-watcher","content":"<task-notification>\n<task-id>native-1</task-id>\n<event>progress</event>\n<summary>Text with <status>completed</status></summary>\n</task-notification>"}
{"type":"user","sessionId":"activity-watcher","content":"<task-notification>\n<task-id>native-1</task-id>\n<status>completed</status>\n</task-notification>"}
EOF
preview_cli _route "$active_window"
eq "monitor reconciliation ignores progress, user text and other sessions" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_monitors}')" 'monitoring 2'
printf '%s\n' '{"type":"queue-operation","operation":"enqueue","sessionId":"activity-watcher","content":"<task-notification>\n<task-id>shell-1</task-id>\n<status>killed</status>\n</task-notification>"}' >>"$activity_log"
preview_cli _route "$active_window"
eq "a terminal shell notification removes only its task without another Stop" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_monitors} #{@pitwall_shell_monitors}')" 'monitoring 1 0'
printf '%s\n' '{"type":"queue-operation","operation":"enqueue","sessionId":"activity-watcher","content":"<task-notification>\n<task-id>native-1</task-id>\n<status>completed</status>\n</task-notification>"}' >>"$activity_log"
preview_cli _route "$active_window"
eq "the last terminal notification releases Monitoring and keeps the result unread" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_monitors} #{@pitwall_state}')" 'review 0 done'
eq "only the final task notification counts as an exit from Monitoring" \
  "$(preview_cli features | awk '$1 == "monitor-finished" { finished=$4 } $1 == "monitor-exit-finished" { exited=$4 } END { print finished,exited }')" '2 1'
activity_hook "$PASSIVE" Stop '{"session_id":"activity-watcher","background_tasks":[]}'
i=0
while [ "$($B display -p -t "$PASSIVE" '#{session_name}')" != review ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "clearing the last watcher reroutes a tab without changing its unread state" \
  "$($B display -p -t "$PASSIVE" '#{session_name} #{@pitwall_state}') $($B display -p -t "$ACTIVE" '#{E:@pitwall-tabs-fmt}' | grep -c ']monitoring')" 'review done 0'
activity_hook "$PASSIVE" Stop '{"session_id":"activity-watcher","background_tasks":[{"type":"shell","status":"running","command":"gh run watch 123"}]}'
activity_hook "$ACTIVE" UserPromptSubmit '{"session_id":"activity-turn"}'
activity_hook "$PASSIVE" PermissionRequest '{"session_id":"activity-watcher"}'
preview_cli _route "$active_window"
eq "an approval still outranks active work and is the only tab marker" \
  "$($B display -p -t "$PASSIVE" '#{session_name}') $($B display -p -t "$ACTIVE" '#{E:@pitwall-glyph-plain}')" 'needs-you ◆ '
activity_hook "$PASSIVE" StopFailure '{"session_id":"activity-watcher","error":"rate_limit"}'
eq "a failure event cannot dismiss an unanswered request" "$($B display -p -t "$PASSIVE" '#{@pitwall_state}')" asking
activity_hook "$PASSIVE" PostToolUse '{"session_id":"activity-watcher"}'
activity_hook "$PASSIVE" StopFailure '{"session_id":"activity-watcher","error":"rate_limit"}'
activity_hook "$ACTIVE" Stop '{"session_id":"activity-turn","background_tasks":[]}'
preview_cli _route "$active_window"
eq "an unread failure stays visible in Monitoring while the watcher runs" \
  "$($B display -p -t "$PASSIVE" '#{session_name}') $($B display -p -t "$ACTIVE" '#{E:@pitwall-glyph-plain}')" 'monitoring ✗ '
eq "the inline summary shows an unread failure outside Review" \
  "$($B display -p -t project:home '#{E:@pitwall-summary}' | grep -c '✗ monitoring')" 1
eq "lane JSON reports both activity markers for the correct pane" \
  "$(preview_cli ls --json | python3 -c 'import json, sys; l = next(l for l in json.load(sys.stdin) if l["id"] == sys.argv[1]); print(l["monitoring"], l["failed"])' "$PASSIVE")" 'True True'
$B kill-session -t '=ui'
$B new-session -d -s ui -x 150 -y 45 "env TERM=xterm-256color PITWALL_FROM=$PASSIVE '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
until_screen 'lanes · workspaces'
keys -l monitoring
until_screen '▌.*activity-fixture'
until_screen 'Background monitor active'
until_screen 'Last turn failed'
$B set -p -t "$PASSIVE" @pitwall_monitors 0
preview_cli _route "$active_window"
eq "an unread failure reaches Review when the watcher stops" \
  "$($B display -p -t "$PASSIVE" '#{session_name}') $($B display -p -t "$ACTIVE" '#{E:@pitwall-glyph-plain}')" 'review ✗ '
activity_hook "$PASSIVE" Stop '{"session_id":"activity-watcher","background_tasks":[]}'
until_screen 'activity-fixture' absent
$B kill-window -t "$active_window"

preview_cli settings grouping state
i=1
while [ "$i" -le 18 ]; do
  quiet=$($B new-window -dP -t project: -F '#{pane_id}' -n "quiet-fixture-$i" 'sleep 300')
  lane "$quiet" idle
  i=$((i + 1))
done
$B kill-session -t '=ui'
$B new-session -d -s ui -x 108 -y 22 "env TERM=xterm-256color '$BASH_BIN' '$ROOT/bin/pitwall-dash'"
until_screen '↓ [1-9][0-9]* more below · type to filter'
keys NPage
until_screen '↑ [1-9][0-9]* above'
keys -l quiet-fixture-18
until_screen '▌.*quiet-fixture-18'
until_screen 'more below · type to filter' absent

# Drive the acknowledgement through an attached tmux client.
eq "review acknowledgement defaults to 10 seconds" "$(preview_cli settings review-after)" 10
preview_cli settings review-after 3
rest=$($B new-window -dP -t '=review:' -F '#{pane_id}' -n ack-rest 'exec sleep 300')
result=$($B new-window -dP -t '=review:' -F '#{pane_id}' -n ack-result 'exec sleep 300')
$B set -p -t "$result" @pitwall_state done \; set -p -t "$result" @pitwall_session ack-session \; set -p -t "$result" @pitwall_since "$(($(date +%s) - 60))"
$B select-window -t "$rest"
$WATCH -f /dev/null new-session -d -x 100 -y 25 "unset TMUX; TERM=xterm-256color exec $B attach -t review"
i=0
while [ -z "$($B list-clients -t '=review')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
result_state() { $B display -p -t "$result" '#{@pitwall_state} #{?#{@pitwall_reviewed},1,0}'; }
result_visit() { $B display -p -t "$result" '#{@pitwall_review_visit}'; }
$B select-window -t "$result"
first_visit=$(result_visit)
sleep 1
eq "a short Review visit leaves the completion unread" "$(result_state)" 'done 0'
$B select-window -t "$rest" \; select-window -t "$result"
eq "returning to Review starts a new visit" "$(test "$(result_visit)" -gt "$first_visit" && echo yes)" yes
sleep 2.2
eq "the abandoned visit cannot acknowledge the new visit" "$(result_state)" 'done 0'
review_signal="$XDG_STATE_HOME/pitwall/ledger/.island"
rm -f "$review_signal"
i=0
while [ "$(result_state)" != 'idle 1' ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "a continuous visit acknowledges the completion" "$(result_state)" 'idle 1'
i=0
while [ "$(preview_cli features | awk '$1 == "review-ack-delay-31-to-120s" {print $4}')" = 0 ] && [ "$i" -lt 20 ]; do
  sleep .1; i=$((i + 1))
done
eq "Review telemetry counts a configured visit and the elapsed time since completion" \
  "$(preview_cli features | awk '$1 == "review-ack-setting-other" { setting=$4 } $1 == "review-ack-delay-31-to-120s" { delay=$4 } END { print setting,delay }')" '1 1'
eq "acknowledging a result wakes Island" "$(test -f "$review_signal" && echo refreshed)" refreshed


# Replay the first result's timer with two completions sharing the same wall-clock second.
for attempt in 1 2; do
  printf '{"session_id":"ack-session"}' | TMUX="$PSOCK,0,0" TMUX_PANE="$result" "$ROOT/bin/pitwall-hook" UserPromptSubmit claude
  printf '{"session_id":"ack-session","background_tasks":[]}' | TMUX="$PSOCK,0,0" TMUX_PANE="$result" "$ROOT/bin/pitwall-hook" Stop claude
  $B set -p -t "$result" @pitwall_since "$now"
  if [ "$attempt" = 1 ]; then
    first_result=$($B display -p -t "$result" '#{pane_pid}:#{@pitwall_session}:#{@pitwall_since}:#{?#{@pitwall_review_generation},#{@pitwall_review_generation},0}')
  fi
done
preview_cli _review-ack "$($B display -p -t "$result" '#{window_id}')" "$result" "$(result_visit)" 3 "$first_result"
eq "a previous timer cannot acknowledge a result from the same clock second" "$(result_state)" 'done 0'

preview_cli settings review-after 0
printf '{"session_id":"ack-session"}' | TMUX="$PSOCK,0,0" TMUX_PANE="$result" "$ROOT/bin/pitwall-hook" UserPromptSubmit claude
printf '{"session_id":"ack-session","background_tasks":[]}' | TMUX="$PSOCK,0,0" TMUX_PANE="$result" "$ROOT/bin/pitwall-hook" Stop claude
eq "a result arriving on the current tab awaits manual acknowledgement at zero" "$(result_state)" 'done 0'
other=$($B new-session -dP -s ack-other -F '#{pane_id}' 'exec sleep 300')
$WATCH new-window -d "unset TMUX; TERM=xterm-256color exec $B attach -t ack-other"
i=0
while [ -z "$($B list-clients -t '=ack-other')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
$B set -p -t "$other" @pitwall_state done
preview_cli settings review-after 1
i=0
while [ "$($B display -p -t "$other" '#{@pitwall_state}')" != idle ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "enabling timed review starts acknowledgement for every attached client" \
  "$(result_state) $($B display -p -t "$other" '#{@pitwall_state} #{@pitwall_reviewed}')" 'idle 1 idle 1'
$WATCH kill-server
$B kill-session -t '=ack-other'

# A resumed thread can start moving before its hooks identify the new thread.
# Leave room for process startup before testing the short idle deadline.
preview_cli settings idle-after 30
resume_pane=$($B new-window -dP -t project: -F '#{pane_id}' -n resumed-agent "exec $FAKE/codex 300")
$B set -p -t "$resume_pane" @pitwall_session old-thread \; set -p -t "$resume_pane" @pitwall_state idle
resume_window=$($B display -p -t "$resume_pane" '#{window_id}')
resume_tty=$($B display -p -t "$resume_pane" '#{pane_tty}')
resume_title() { printf '\033]2;%s\007' "$1" >"$resume_tty"; }
resume_where() { $B display -p -t "$resume_pane" '#{session_name}'; }
i=0
while [ "$($B display -p -t "$resume_pane" '#{pane_current_command}')" != codex ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
preview_cli _route "$resume_window"
eq "a quiet resumed pane initially routes through Review" "$(resume_where)" review
resume_title '⠙ Resumed thread | project'
i=0
while [ "$(resume_where)" != working ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "a busy Codex title routes a resumed tab to Working without reassigning the thread" \
  "$($B display -p -t "$resume_pane" '#{session_name} #{E:@pitwall-state-fmt} #{@pitwall_session}')" 'working working old-thread'
preview_cli settings idle-after 3
resume_title 'Resumed thread | project'
i=0
while [ "$(resume_where)" != review ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "returning to a quiet title sends the resumed pane back through Review" "$(resume_where)" review
quiet_activity=$($B display -p -t "$resume_pane" '#{window_activity}')
i=0
while [ "$(resume_where)" != pitwall-idle ] && [ "$i" -lt 55 ]; do
  printf '\033[2Jredraw %s' "$i" >"$resume_tty"
  sleep .1
  i=$((i + 1))
done
eq "terminal redraws do not extend a quiet tab's Review deadline" \
  "$(resume_where) $(test "$($B display -p -t "$resume_pane" '#{window_activity}')" -gt "$quiet_activity" && echo redrawn)" 'pitwall-idle redrawn'

preview_cli settings review-after 3
$B set -p -t "$resume_pane" @pitwall_state done
preview_cli _route "$resume_window"
$B select-window -t "$resume_pane"
$WATCH -f /dev/null new-session -d -x 100 -y 25 "unset TMUX; TERM=xterm-256color exec $B attach -t review"
i=0
while [ -z "$($B list-clients -t '=review')" ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
sleep 1.2
resume_title '⠙ Resumed thread | project'
sleep .6
resume_title 'Resumed thread | project'
sleep 1.4
eq "foreground work invalidates a pending acknowledgement on the same tab" \
  "$($B display -p -t "$resume_pane" '#{@pitwall_state}')" done
i=0
while [ "$($B display -p -t "$resume_pane" '#{@pitwall_state}')" != idle ] && [ "$i" -lt 40 ]; do sleep .1; i=$((i + 1)); done
eq "after returning to rest the visible result starts a fresh acknowledgement" \
  "$($B display -p -t "$resume_pane" '#{@pitwall_state} #{@pitwall_reviewed}')" 'idle 1'
$WATCH kill-server
$B kill-server

if [ "$(uname -s)" = Darwin ] && xcode-select -p >/dev/null 2>&1 &&
  swift --version 2>/dev/null | grep -Eq 'Swift version ([6-9]|[0-9]{2,})\.'; then
  swift test --package-path "$ROOT/macos" || fail=1
fi

exit $fail
