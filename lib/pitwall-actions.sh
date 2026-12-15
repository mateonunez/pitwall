# shellcheck shell=sh
# A local action targets one pane generation and the conversation observed in it.
LANE_ACTION_TARGET='#{pid}:#{start_time}/#{pane_id}/#{pane_pid}/#{@pitwall_harness}/#{@pitwall_session}'
LANE_ACTION_VERSION='#{?#{==:#{E:@pitwall-state-fmt},asking},#{?#{@pitwall_request},#{@pitwall_request},-},#{?#{@pitwall_review_generation},#{@pitwall_review_generation},-}}'
LANE_ACTION_SINCE='#{?#{@pitwall_since},#{@pitwall_since},-}'

lane_action_guard() {
  case $1 in '' | *[!A-Za-z0-9:/%_.-]*) return 1 ;; esac
  case $2 in %?*) ;; *) return 1 ;; esac
  case ${2#%} in *[!0-9]*) return 1 ;; esac
  case $1 in */"$2"/*) ;; *) return 1 ;; esac
  action_guard="#{&&:#{==:$LANE_ACTION_TARGET,$1},#{&&:#{==:#{pane_dead},0},#{&&:#{E:@pitwall-state-fmt},#{!=:#{E:@pitwall-state-fmt},gone}}}}"
}

lane_action_apply() (
  binding=$1 pane=$2 command=$3
  lane_action_guard "$binding" "$pane" || return 1
  if [ "$#" -gt 3 ]; then
    case $4 in asking | done) ;; *) return 1 ;; esac
    case $5:$6 in *[!0-9:.-]*) return 1 ;; esac
    revision="#{&&:#{==:$LANE_ACTION_SINCE,$5},#{==:$LANE_ACTION_VERSION,$6}}"
    # A title can signal attention while work continues. Only hook requests accept shortcuts.
    [ "$4" != asking ] || revision="#{&&:#{==:#{@pitwall_state},asking},$revision}"
    action_guard="#{&&:$action_guard,#{&&:#{==:#{E:@pitwall-state-fmt},$4},$revision}}"
  fi
  applied=$(tmux if-shell -F -t "$pane" "$action_guard" "$command; display-message -p yes" 2>/dev/null) || return 1
  [ "$applied" = yes ]
)

lane_action_send() (
  # Hex keys keep user text out of tmux's command parser. Submit in the same guarded command.
  bytes=$(printf '%s' "$3" | LC_ALL=C od -An -v -tx1 | tr '\n' ' ')
  [ -n "$bytes" ] || return 1
  lane_action_apply "$1" "$2" "send-keys -t '$2' -H $bytes; send-keys -t '$2' Enter"
)
