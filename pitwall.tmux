#!/usr/bin/env sh
# pitwall: TPM entry. Wires the lane formats, keys and tmux hooks into the running server.
# Safe to run again: every change is idempotent. Nothing here starts a process per redraw.

DIR=$(cd "$(dirname "$0")" && pwd)
. "$DIR/lib/pitwall-settings.sh"
. "$DIR/lib/pitwall-preview.sh"
TAB=$(printf '\t')
"$DIR/bin/pitwall" settings _load

opt() { v=$(tmux show -gqv "$1"); printf %s "${v:-$2}"; }

LIGHT='#{||:#{==:#{@pitwall-theme},light},#{&&:#{!=:#{@pitwall-theme},dark},#{==:#{client_theme},light}}}'
tmux set -g @pitwall-light "$LIGHT"
tone() { printf '%s' "#{?$LIGHT,$1,$2}"; }
ASK=$(opt @pitwall-color-asking "$(tone '#854600' '#f59e0b')")
DONE=$(opt @pitwall-color-done "$(tone '#11683b' '#00c758')")
GONE=$(opt @pitwall-color-gone "$(tone '#b0202b' '#fb2c36')")
TEXT=$(tone '#20252d' '#f3f4f6')
MUTED=$(tone '#4b5665' '#b0b8c5')
DIM=$(tone '#536071' '#a2adbd')
SEP=$(tone '#6a7482' '#8591a2')
tmux set -g @pitwall-tone-text "$TEXT" \; set -g @pitwall-tone-muted "$MUTED" \
  \; set -g @pitwall-tone-dim "$DIM" \; set -g @pitwall-tone-sep "$SEP" \
  \; set -g @pitwall-tone-warn "$ASK" \; set -g @pitwall-tone-danger "$GONE"
KEY_NEXT=$(opt @pitwall-key-next 'a')
KEY_RESTORE=$(opt @pitwall-key-restore 'R')
KEY_DASH=$(opt @pitwall-key-dashboard 'Space')

# The processes that make a pane a lane even before (or without) a hook. Claude Code shows up as its version,
# e.g. 2.1.323; Hermes runs as python, so it is told by its title instead (below).
AGENT=$(opt @pitwall-agents '^(claude|[0-9.]+|codex|gemini|qwen|opencode|grok|pi|droid|amp|cursor-agent|copilot|crush|goose|aider|kiro-cli)$')
tmux set -g @pitwall_agent_regex "$AGENT"
AGENT='#{@pitwall_agent_regex}'

# A lane is a pane running an agent; a window can hold several. Codex's title can show pending async questions
# while its hooks still report an active turn. Its spinner can also identify a resumed thread before the first hook.
TITLE_ASKING='#{m/r:^(● )?[[] [!.] []] Action Required( |$),#{pane_title}}'
TITLE_WORKING='#{m/r:^(● )?[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⣾⣽⣻⢿⡿⣟⣯⣷],#{pane_title}}'
CODEX_PANE='#{==:#{pane_current_command},codex}'
CODEX_TITLE_ASKING="#{&&:$CODEX_PANE,$TITLE_ASKING}"
CODEX_TITLE_WORKING="#{&&:$CODEX_PANE,#{&&:$TITLE_WORKING,#{!=:#{@pitwall_state},asking}}}"
tmux set -g @pitwall-state-fmt "#{?$CODEX_TITLE_ASKING,asking,#{?$CODEX_TITLE_WORKING,working,#{?#{@pitwall_state},#{@pitwall_state},#{?$TITLE_ASKING,asking,#{?$TITLE_WORKING,working,#{?#{m/r:$AGENT,#{pane_current_command}},#{?#{m/r:^[✶✻✽✢·*],#{pane_title}},working,idle},#{?$HERMES_TITLE,idle,}}}}}}}"

# Codex can finish a turn without Stop. Recover only after seeing a busy title for the same tracked turn.
CODEX_WORKING='#{&&:#{==:#{pane_current_command},codex},#{&&:#{==:#{@pitwall_harness},codex},#{==:#{@pitwall_state},working}}}'
TITLE_ACTIVE="#{||:$TITLE_WORKING,$TITLE_ASKING}"
TITLE_TURN='#{?#{@pitwall_turn},#{@pitwall_turn},#{@pitwall_since}}'
TITLE_ARMED="#{==:#{@pitwall_codex_title_turn},$TITLE_TURN}"
tmux set -g @pitwall-codex-title-rest "#{&&:$CODEX_WORKING,#{?$TITLE_ACTIVE,0,1}}"
tmux set-hook -gw 'pane-title-changed[79]' "
  if -F '#{!=:$CODEX_TITLE_ASKING,#{?#{@pitwall_codex_title_attention},1,0}}' {
    if -F '$CODEX_TITLE_ASKING' {
      set -p @pitwall_codex_title_attention 1
    } {
      set -pu @pitwall_codex_title_attention
      if -F '#{==:#{E:@pitwall-state-fmt},working}' { run-shell -b \"'$DIR/bin/pitwall-tick'\" }
    }
    run-shell -b \"'$DIR/bin/pitwall' _lane-changed '#{window_id}'\"
  }
  if -F '$CODEX_WORKING' {
    if -F '$TITLE_ACTIVE' {
      if -F '#{?$TITLE_ARMED,0,1}' { set -pF @pitwall_codex_title_turn '$TITLE_TURN' }
    } {
      if -F '$TITLE_ARMED' {
        set -pu @pitwall_codex_title_turn
        run-shell -b \"TMUX_PANE='#{pane_id}' '$DIR/bin/pitwall-hook' TitleRest codex #{q:@pitwall_session} #{q:@pitwall_since} #{q:@pitwall_turn} </dev/null\"
      }
    }
  }"

S='#{E:@pitwall-state-fmt}'
# Active work keeps a split tab in Working. Unread completions remain on their panes.
tmux set -g @pitwall-window-fmt "#{?#{m:*asking*,#{P:$S }},asking,#{?#{m:*working*,#{P:$S }},working,#{?#{m:*done*,#{P:$S }},done,#{?#{m:*idle*,#{P:$S }},idle,#{?#{m:*gone*,#{P:$S }},gone,}}}}}"
W='#{E:@pitwall-window-fmt}'
# Resolve each managed workspace colour once. Text uses the higher-contrast of black and white.
workspace_colours() {
  bg_format='' fg_format=''
  for bucket in $MANAGED_BUCKETS; do
    settings_spec "color-$bucket" || continue
    value=$(opt "@pitwall-color-$bucket" "$default")
    settings_valid || value=$default
    hex=${value#\#}; red=${hex%????}; green=${hex#??}; green=${green%??}; blue=${hex#????}
    fg=$(awk -v r="$((0x$red))" -v g="$((0x$green))" -v b="$((0x$blue))" '
      function linear(v) { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ^ 2.4 }
      BEGIN { print (.2126 * linear(r) + .7152 * linear(g) + .0722 * linear(b) > .179 ? "#000000" : "#ffffff") }'
    )
    is_bucket="#{==:#{@pitwall_managed_bucket},$bucket}"
    bg_format="#{?$is_bucket,$value,$bg_format}"
    fg_format="#{?$is_bucket,$fg,$fg_format}"
    if [ "$bucket" = draft ]; then
      tmux set -g @pitwall_draft_bg "$value" \; set -g @pitwall_draft_fg "$fg" \; \
        set -g @pitwall-draft-chip "#[push-default]#[bg=$value fg=$fg bold] Draft #[default]#[pop-default] "
    fi
  done
}
workspace_colours
AUTO_ON='#{==:#{@pitwall_automanaged},on}'
tmux set -g @pitwall-workspace-accent "#{?$AUTO_ON,$bg_format,}"
WORKING_GROUP="#{&&:$AUTO_ON,#{==:#{@pitwall_managed_bucket},working}}"
TMUX_VERSION=$(tmux display -p '#{version}')
groups='' workspace_order=''
for bucket in $MANAGED_BUCKETS; do
  show_group="#{&&:#{==:#{@pitwall_managed_bucket},$bucket},$WORKSPACE_VISIBLE}"
  groups="$groups#{S:#{?$show_group,#{E:@pitwall-tabs-session},}}"
  workspace_order="$workspace_order#{S:#{?$show_group,#{session_id} ,}}"
done
not_managed="#{?#{m/r:^($(printf '%s' "$MANAGED_BUCKETS" | tr ' ' '|'))\$,#{@pitwall_managed_bucket}},0,1}"
tmux set -g @pitwall-workspace-order "$workspace_order#{S:#{?$not_managed,#{session_id} ,}}"
HAS_DRAFT="#{&&:$AUTO_ON,#{&&:#{==:$W,idle},$DRAFT_TABS}}"
DRAFT_IN_GROUP="#{&&:$HAS_DRAFT,#{&&:#{==:#{@pitwall-layout},tabs},#{==:#{@pitwall_managed_bucket},draft}}}"
DRAFT_CHIP="#{?#{&&:#{!=:#{@pitwall-layout},tabs},$HAS_DRAFT},#{E:@pitwall-draft-chip},}"
FAILED_TAB_UNREAD="#{&&:$AUTO_ON,$WINDOW_FAILED}"
glyph() { # $1 asking style, $2 done style, $3 gone style
  printf '%s' "#{?$DRAFT_IN_GROUP,,#{?#{==:$W,asking},$1◆ ,#{?#{==:$W,done},#{?$FAILED_TAB_UNREAD,$3✗ ,$2✓ },#{?#{==:$W,working},#{?#{@pitwall_spin},#{@pitwall_spin},⠙} ,#{?#{==:$W,idle},○ ,#{?#{==:$W,gone},$3✗ ,}}}}}}$DRAFT_CHIP"
}
# The colour also carries to the window name that follows; the current window keeps its own style.
# A lane asking for longer than @pitwall-urgent-after turns its window's ◆ red. (Built in single quotes: the shell
# would brace-expand this format inside a nested substitution.)
ASKING='#{?#{m:*1*,#{P:#{@pitwall_urgent} }},#[fg='"$GONE"' bold],#[fg='"$ASK"' bold]}'
URGENT='#{?#{m:*1*,#{P:#{@pitwall_urgent} }},#[fg='"$GONE"' bold],}'
tmux set -g @pitwall-glyph "$(glyph "$ASKING" "#[fg=$DONE bold]" "#[fg=$GONE]")"
tmux set -g @pitwall-glyph-plain "$(glyph '' '' '')"
# Right side: other workspaces with a lane that needs you, this workspace's lanes that do, lanes waiting to be
# restored after a crash, the plugins' pieces (OpenTimeline's Needs you), then the usage limits.
OTHER_OUTCOME="#{?#{m:*x*,#{W:#{?$FAILED_TAB_UNREAD,x,}}},#[fg=$GONE]✗ #{session_name}  ,#{?#{m:*done*,#{W:#{P:$S }}},#[fg=$DONE]✓ #{session_name}  ,}}"
OTHERS="#{S:#{?#{!=:#{session_name},#{client_session}},#{?#{m:*asking*,#{W:#{P:$S }}},#[fg=$ASK bold]◆ #{session_name}#[nobold]  ,$OTHER_OUTCOME},}}"
UNREAD_MARK="#{?#{&&:$AUTO_ON,$FAILED_UNREAD},#[fg=$GONE bold]✗ ,#[fg=$DONE bold]✓ }"
tmux set -g @pitwall-summary "$OTHERS#{W:#{P:#{?#{==:$S,asking},#[fg=$ASK bold]◆ ,}#{?#{==:$S,done},$UNREAD_MARK,}}}#[nobold]#{?#{&&:#{@pitwall_restorable},#{!=:#{@pitwall_restorable},0}},#[fg=$ASK]↺ #{@pitwall_restorable}  ,}#{E:@pitwall-segments}#{?#{@pitwall_quota},#{E:@pitwall_quota}  ,}"

# Put the glyph before the window name in whatever format the theme already has.
inject() { # $1 option, $2 glyph option
  f=$(tmux show -gv "$1")
  case $f in *@pitwall-*) return ;; esac
  case $f in
    *'#W'*) f=$(printf '%s' "$f" | sed "s/#W/#{E:$2}#W/") ;;
    *) f="#{E:$2}$f" ;;
  esac
  tmux set -g "$1" "$f"
}
inject window-status-format @pitwall-glyph
inject window-status-current-format @pitwall-glyph-plain

r=$(tmux show -gv status-right)
case $r in *@pitwall-summary*) ;; *) tmux set -g status-right "#{E:@pitwall-summary}#[default]$r" ;; esac

# --- tabs layout (@pitwall-layout tabs) ---------------------------------------------------------------------
# Top: the status line, moved up, as Chrome-style tab groups: each workspace a pill, the one you are in open with
# its windows as tabs. Bottom: tmux keeps every status line together, so the bottom bar is the border of the panes
# that touch the bottom: usage limits on the left, the machine and the clock on the right (bin/pitwall-sys).
# Formats live in options; status-format[0] and pane-border-format only point at them, so switching back can
# tell what pitwall set and undo exactly that.
status_layout=$(opt @pitwall-layout inline)
status_mouse=$(tmux list-keys -T root 2>/dev/null | awk '$4 == "MouseDown1Status" { sub(/^bind-key +-T +root +MouseDown1Status +/, ""); print; exit }')
native_status_mouse=''
case $status_mouse in
  'select-window -t =' | 'select-window -t=' | *'m/r:^pw@'*'select-window -t'*) native_status_mouse=select-window ;;
  'switch-client -t =' | 'switch-client -t=' | *'m/r:^pw@'*) native_status_mouse=switch-client ;;
esac
if [ "$status_layout" = tabs ]; then
  STRIP=$(opt @pitwall-color-strip "$(tone '#f3f3f0' '#111111')")
  TABBG=$(opt @pitwall-color-tab "$(tone '#e3e7ed' '#2a2a2a')")
  PILL=$(opt @pitwall-color-pill "$(tone '#e5e8ec' '#23262b')")
  HEREBG=$(tone '#ffdfad' '#f59e0b')
  if [ "$(opt @pitwall-tab-caps on)" = on ]; then L='' R=''; else L=' ' R=' '; fi # Nerd Font half circles
  count() { printf '%s' "#{n:#{W:#{P:#{?$1,x,}}}}"; }
  A=$(count "#{==:$S,asking}") K=$(count "#{==:$S,working}")
  D=$(count "#{&&:#{==:$S,done},#{?#{&&:$AUTO_ON,$ACTIVITY_FAILED},0,1}}") F=$(count "#{&&:$AUTO_ON,$FAILED_UNREAD}")
  M="#{?#{==:#{@pitwall_managed_bucket},monitoring},$WORKSPACE_WINDOWS,0}"
  tmux set -g @pitwall-tabs-workspace-fg "#{?$AUTO_ON,$fg_format,}"
  workspace_bg='#{E:@pitwall-workspace-accent}' workspace_fg='#{E:@pitwall-tabs-workspace-fg}'
  here_bg="#{?$workspace_bg,$workspace_bg,$HEREBG}" here_fg="#{?$workspace_fg,$workspace_fg,#201506}"
  away_bg="#{?$workspace_bg,$workspace_bg,$PILL}" away_fg="#{?$workspace_fg,$workspace_fg,$DIM}"
  tab_bg="#{?$workspace_bg,$workspace_bg,#{?$HAS_DRAFT,#{@pitwall_draft_bg},$TABBG}}"
  tab_fg="#{?$workspace_fg,$workspace_fg,#{?$HAS_DRAFT,#{@pitwall_draft_fg},$TEXT}}"
  tab_number="#{?#{||:$HAS_DRAFT,$workspace_bg},$tab_fg,$ASK}"
  managed_glyph=$(glyph "$URGENT" '' '')
  tmux set -g @pitwall-tabs-managed-glyph "$managed_glyph"
  tab_glyph="#{?$workspace_bg,#{E:@pitwall-tabs-managed-glyph},#{E:@pitwall-glyph}}"
  away_ask="#{?$workspace_fg,$workspace_fg,$ASK}" away_done="#{?$workspace_fg,$workspace_fg,$DONE}"
  away_work="#{?$workspace_fg,$workspace_fg,$MUTED}"
  # Never count visible groups inside a tab format: tmux 3.7c reuses the outer window loop's array.
  X='#{e|-:#{e|/:#{e|-:#{client_width},#{e|*:#{server_sessions},12}},#{session_windows}},7}'
  tmux set -g @pitwall-tab-width "#{?#{e|<:$X,6},6,#{?#{e|>:$X,24},24,$X}}"
  NAME='#{=/#{E:@pitwall-tab-width}/…:window_name}'
  tab_open="#[fg=$tab_bg bg=$STRIP nounderscore]$L"
  tab_close="#[fg=$tab_bg bg=$STRIP nobold nounderscore]$R"
  normal_off="#[fg=$DIM bg=$STRIP underscore us=$here_bg] #{window_index} #{E:@pitwall-glyph}#[fg=$MUTED nobold]$NAME "
  TAB_OFF="#[range=window|#{window_index}]$normal_off#[norange]"
  TAB_ON="#[range=window|#{window_index}]$tab_open#[fg=$tab_number bg=$tab_bg bold underscore us=$tab_fg]#{window_index} #[fg=$tab_fg nobold]$tab_glyph#[fg=$tab_fg bold]$NAME$tab_close#[norange]"
  tmux set -g @pitwall-tabs-window "$TAB_OFF" \; set -g @pitwall-tabs-current "$TAB_ON"
  HERE="#[range=session|#{session_id}]#[fg=$here_bg bg=$STRIP]$L#[fg=$here_fg bg=$here_bg bold]#{session_name}#[fg=$here_bg bg=$STRIP nobold]$R#[norange] #{W:#{?$EMPTY_WINDOW,,#{E:@pitwall-tabs-window}},#{?$EMPTY_WINDOW,,#{E:@pitwall-tabs-current}}}#[nounderscore bg=$STRIP]   "
  AWAY="#[range=session|#{session_id}]#[fg=$away_bg bg=$STRIP]$L#[fg=$away_fg bg=$away_bg]#{session_name}#{?$A, #[fg=$away_ask bold]◆$A#[nobold],}#{?$M, ◉$M,}#{?$D, #[fg=$away_done bold]✓$D#[nobold],}#{?$F, ✗$F,}#{?$K, #[fg=$away_work]#{?#{@pitwall_spin},#{@pitwall_spin},⠙}$K,}#[fg=$away_bg bg=$STRIP]$R#[norange]  "
  # Native window ranges use indices in the client's workspace. A pinned tab needs its global window ID.
  work_range='#[norange]'
  case $TMUX_VERSION:$native_status_mouse in
    3.2*:* | 3.3*:* | *:) ;; # shortcut: pinned tabs are read-only without user ranges or with custom mouse bindings
    *)
      tmux bind-key -T root MouseDown1Status if-shell -F '#{m/r:^pw@[0-9]+$,#{mouse_status_range}}' \
        "run-shell -C 'switch-client -t :#{s/^pw//:mouse_status_range}'" "$native_status_mouse -t ="
      work_range='#[range=user|pw#{window_id}]' ;;
  esac
  work_window="$work_range#[fg=$MUTED bg=$STRIP underscore us=$away_bg] #{window_index} #{E:@pitwall-glyph}$NAME #[norange]"
  AWAY_WORK="#[range=session|#{session_id}]#[fg=$away_bg bg=$STRIP]$L#[fg=$away_fg bg=$away_bg]#{session_name}#[fg=$away_bg bg=$STRIP]$R#[norange]#{W:#{?#{==:$W,working},$work_window,}}#[nounderscore]   "
  current_session='#{==:#{session_name},#{client_session}}'
  tmux set -g @pitwall-tabs-away "#{?$WORKING_GROUP,$AWAY_WORK,$AWAY}"
  tmux set -g @pitwall-tabs-session "#{?$current_session,$HERE,#{E:@pitwall-tabs-away}}"
  groups="#{?$AUTO_ON,$groups,}#{S:#{?#{?$AUTO_ON,$not_managed,1},#{E:@pitwall-tabs-session},}}"
  RIGHT="#{?client_prefix,#[fg=$ASK bold]prefix#[nobold]  ,}#{?#{&&:#{@pitwall_restorable},#{!=:#{@pitwall_restorable},0}},#[fg=$ASK]↺ #{@pitwall_restorable}  ,}#{E:@pitwall-segments}"
  tmux set -g @pitwall-tabs-fmt "#[fill=$STRIP bg=$STRIP]#[align=left] $groups#[align=right bg=$STRIP]$RIGHT"
  # The right side gives way as the pane narrows: everything, then cpu, memory and disk, then the clock alone.
  ROOM='#{e|-:#{pane_width},#{?pane_at_left,60,0}}'
  FULL="#{E:@pitwall-rule-segments}#{?#{@pitwall_system},#{E:@pitwall_system}#[fg=$SEP] · ,}#[fg=$TEXT]#{@pitwall_clock} #[default]" # plugins' rule pieces first
  SHORT="#{?#{@pitwall_system_short},#{E:@pitwall_system_short}#[fg=$SEP] · ,}#[fg=$TEXT]#{=5:@pitwall_clock} #[default]"
  CLOCK="#[fg=$TEXT]#{=5:@pitwall_clock} #[default]"
  tmux set -g @pitwall-rule-fmt "#{?pane_at_bottom,#[fill=$STRIP bg=$STRIP]#{?pane_at_left,#[fg=$MUTED] #{?#{@pitwall_quota},#{E:@pitwall_quota} ,},}#[align=right]#{?pane_at_right, #{?#{e|>=:$ROOM,92},$FULL,#{?#{e|>=:$ROOM,48},$SHORT,$CLOCK}},},}"
  # Remember what the theme had, once, to give it back if the layout is switched off.
  if [ "$(tmux show -gqv 'status-format[0]')" != '#{E:@pitwall-tabs-fmt}' ]; then
    tmux set -g @pitwall_prev_status "$(tmux show -gqv 'status-format[0]')" \
      \; set -g @pitwall_prev_position "$(tmux show -gv status-position)" \
      \; set -g @pitwall_prev_border "$(tmux show -gwv pane-border-status)" \
      \; set -g @pitwall_prev_border_format "$(tmux show -gwv pane-border-format)"
  fi
  tmux set -g 'status-format[0]' '#{E:@pitwall-tabs-fmt}' \; set -g status-position top \
    \; setw -g pane-border-status bottom \; setw -g pane-border-format '#{E:@pitwall-rule-fmt}'
  tmux set -g @pitwall_clock "$(date '+%H:%M %d %b')"
  tmux set-hook -g 'client-attached[76]' "run-shell -b \"'$DIR/bin/pitwall-sys'\""
  tmux set -gu @pitwall_sys_pid \; run-shell -b "'$DIR/bin/pitwall-sys'" # a running one hands over at its next tick
elif [ "$(tmux show -gv 'status-format[0]')" = '#{E:@pitwall-tabs-fmt}' ]; then
  if tmux show -g @pitwall_prev_status >/dev/null 2>&1; then
    tmux set -g 'status-format[0]' "$(tmux show -gqv @pitwall_prev_status)"
  else tmux set -gu 'status-format[0]'; fi
  if tmux show -g @pitwall_prev_border_format >/dev/null 2>&1; then
    tmux setw -g pane-border-format "$(tmux show -gqv @pitwall_prev_border_format)"
  else tmux setw -gu pane-border-format; fi
  tmux set -g status-position "$(opt @pitwall_prev_position bottom)" \
    \; setw -g pane-border-status "$(opt @pitwall_prev_border off)" \
    \; set -gu @pitwall_prev_status \; set -gu @pitwall_prev_border_format \
    \; set -gu @pitwall_prev_position \; set -gu @pitwall_prev_border \; set-hook -gu 'client-attached[76]'
fi
if [ "$status_layout" != tabs ]; then
  case $status_mouse in *'m/r:^pw@'*) tmux bind-key -T root MouseDown1Status "$native_status_mouse" -t '=' ;; esac
fi

# Agent windows are named after the agent's directory instead of the process (2.1.323 → dotfiles).
# The hook records it (@pitwall_name): the pane's current path follows every command the agent runs.
a=$(tmux show -gv automatic-rename-format)
case $a in
  *'@pitwall_rename_base'*) ;;
  *)
    # Unwrap the previous Pitwall format before adding a live switch for the preference.
    case $a in
      '#{?#{@pitwall_name},#{@pitwall_name},'*'#{b:pane_start_path},'*) a=${a#*'#{b:pane_start_path},'}; a=${a%??} ;;
    esac
    tmux set -g @pitwall_rename_base "$a"
    tmux set -g automatic-rename-format "#{?#{==:#{@pitwall-rename},off},#{E:@pitwall_rename_base},#{?#{@pitwall_name},#{@pitwall_name},#{?#{&&:#{m/r:$AGENT,#{pane_current_command}},#{pane_start_path}},#{b:pane_start_path},#{E:@pitwall_rename_base}}}}"
    ;;
esac

# Visiting a window clears its unread panes immediately in classic mode, after a continuous visit in Automanaged.
# A new routed workspace selects its first tab without a viewer; keep its unread mark until someone visits.
CLEAR="if -F '#{&&:#{m:*done*,#{P:#{@pitwall_state} }},#{?#{||:#{@pitwall_managed_workspace},#{@pitwall_managed_bucket}},#{session_attached},1}}' \"run-shell -b \\\"'$DIR/bin/pitwall' seen '#{window_id}'\\\"\""
ACK="if -F '$REVIEW_VISIBLE' {
  set -wF @pitwall_review_visit '$REVIEW_NEXT'
  if -F '#{m:*done*,#{P:#{E:@pitwall-state-fmt} }}' { run-shell -b \"'$DIR/bin/pitwall' _review '#{window_id}' '$REVIEW_VISIT'\" }
}"
CLEAR="if -F '$AUTO_ON' { $ACK } { $CLEAR }"
tmux set-hook -g 'session-window-changed[73]' "$CLEAR"
tmux set-hook -g 'client-session-changed[73]' "$CLEAR"
tmux set-hook -g 'client-attached[73]' "$CLEAR"

# A route deferred while a tab is visible gets a new chance when the client leaves.
ROUTE="if -F '#{==:#{@pitwall_automanaged},on}' \"run-shell -b \\\"'$DIR/bin/pitwall' _route\\\"\""
for h in session-window-changed client-session-changed client-detached session-closed; do
  tmux set-hook -g "${h}[80]" "$ROUTE"
done
# A window becomes eligible when its last shell closes, or when a hookless agent is recognized.
ROUTE_TAB="run-shell -b \"'$DIR/bin/pitwall' _route '#{window_id}'\""
tmux set-hook -g 'after-new-window[80]' "if -F '$ROUTE_NEEDED' { $ROUTE_TAB }"
tmux set-hook -g 'window-layout-changed[80]' "if -F '$ROUTE_NEEDED' { $ROUTE_TAB }"
tmux set-hook -gw 'pane-title-changed[80]' "
  if -F '#{&&:#{||:#{==:#{pane_current_command},codex},#{?@pitwall_session,0,1}},$ROUTE_NEEDED}' { $ROUTE_TAB }
  if -F '#{&&:$REVIEW_VISIBLE,#{&&:#{==:#{pane_current_command},codex},#{==:#{@pitwall_state},done}}}' {
    if -F '$TITLE_WORKING' { set -pF @pitwall_review_generation '#{e|+|:$REVIEW_GENERATION,1}' } {
      run-shell -b \"'$DIR/bin/pitwall' _review '#{window_id}' '$REVIEW_VISIT'\"
    }
  }"
tmux if-shell -F '#{==:#{@pitwall_automanaged},on}' "run-shell -b \"'$DIR/bin/pitwall' _route\""

# With renumber-windows on, a window moving out of a session closes its gap too, not only one that closes
# (prefix . , the dashboard's move, pitwall move). Deferred: while the hook runs, the window is still linked.
tmux set-hook -g 'window-unlinked[75]' "if -F '#{renumber-windows}' \"run-shell -b \\\"'$DIR/bin/pitwall' _reindex '#{hook_session_name}' '#{hook_window}'\\\"\""
# A workspace saved as a recipe (pitwall up --save) stays current as its tabs change.
SAVE="run-shell -b \"'$DIR/bin/pitwall' _autosave '#{?hook_session_name,#{hook_session_name},#{session_name}}'\""
for h in after-new-window after-split-window window-unlinked; do tmux set-hook -g "${h}[77]" "$SAVE"; done
tmux set-hook -gw 'window-renamed[77]' "$SAVE" \; set-hook -gp 'pane-exited[77]' "$SAVE" # a window's and a pane's own hooks
[ "$(tmux show -gv renumber-windows)" = on ] && tmux run-shell -b "'$DIR/bin/pitwall' _reindex"

# Board and jump. The dashboard owns its navigation keys so it can also support Colemak.
# The dashboard wants a bash that reads with sub-second timeouts; the macOS /bin/bash 3.2 only manages whole seconds.
BASH_BIN=bash
for b in /opt/homebrew/bin/bash /usr/local/bin/bash; do [ -x "$b" ] && BASH_BIN=$b && break; done
# Every key carries a note (-N), so tmux's own help (prefix ?) lists pitwall's keys too. One key opens the
# dashboard, where everything else is; the jump and restore keep keys of their own because they are one step.
# tmux 3.7c lets scrolling panes overwrite a centred popup's top edge with status at the top.
DASH_Y=C
if [ "$TMUX_VERSION" = 3.7c ]; then
  DASH_Y='#{?#{&&:#{!=:#{status},off},#{==:#{status-position},top}},0,#{popup_centre_y}}'
fi
remember_key() {
  old=$(tmux show -gqv "@pitwall_bound_$1")
  if [ -n "$old" ] && [ "$old" != "$2" ]; then
    case $(settings_binding "$old") in
      *"$DIR/bin/pitwall"*) tmux unbind-key -T prefix -- "$old" ;;
    esac
  fi
  tmux set -g "@pitwall_bound_$1" "$2"
}
remember_key dashboard "$KEY_DASH"
remember_key next "$KEY_NEXT"
remember_key restore "$KEY_RESTORE"
set -- -b rounded -S 'fg=#767676'
case $TMUX_VERSION in 3.2*) set -- ;; esac
tmux bind -N "pitwall: the dashboard (type to find a lane, a workspace or an action; tab for actions)" "$KEY_DASH" display-popup -E -w 84% -h 78% -y "$DASH_Y" "$@" "'$BASH_BIN' '$DIR/bin/pitwall-dash'"
tmux bind -N "pitwall: next lane that needs you (again to cycle)" "$KEY_NEXT" run-shell "'$DIR/bin/pitwall' next"
tmux bind -N "pitwall: find a recoverable lane" "$KEY_RESTORE" display-popup -E -w 84% -h 78% -y "$DASH_Y" "$@" "'$BASH_BIN' '$DIR/bin/pitwall-dash' --restore"
for direction in p n; do
  if [ "$direction" = p ]; then key='('; else key=')'; fi
  case $(settings_binding "$key") in
    *" switch-client -$direction" | *"$DIR/bin/pitwall' _cycle $direction"*)
      tmux bind-key -T prefix "$key" if-shell -F "$AUTO_ON" \
        "run-shell \"'$DIR/bin/pitwall' _cycle $direction #{q:client_name}\"" "switch-client -$direction" ;;
  esac
done
# Keys earlier versions bound and the dashboard replaces: unbound only while they still point at pitwall.
for k in $(tmux list-keys -T prefix 2>/dev/null | awk '/pitwall-board|pitwall-ws/ { for (i = 1; i < NF; i++) if ($i == "prefix") { print $(i + 1); break } }'); do
  tmux unbind "$k"
done

# Lanes may already be working when the plugin loads (or a client attaches): start the spinner.
tmux set-hook -g 'client-attached[74]' "run-shell -b \"'$DIR/bin/pitwall-tick'\""
tmux run-shell -b "'$DIR/bin/pitwall-tick'"

# Checkpoint lane layout after a burst of changes and update the recovery badge.
CHECKPOINT="if -F '#{?@pitwall_restore_pending,0,1}' { set -g @pitwall_restore_pending 1; run-shell -b -d 1 \"'$DIR/bin/pitwall' _restore-checkpoint\" }"
for h in client-attached session-created session-renamed session-closed window-unlinked; do
  tmux set-hook -g "${h}[81]" "$CHECKPOINT"
done
for h in window-layout-changed window-renamed; do
  tmux set-hook -gw "${h}[81]" "$CHECKPOINT"
done
tmux if-shell -F '#{?@pitwall_restore_pending,0,1}' "$CHECKPOINT"

# Refresh the usage limits in the background.
[ "$(opt @pitwall-quota on)" = on ] && tmux run-shell -b "'$DIR/bin/pitwall' quota --refresh"
# The plugins: their index (what listens to lane events, the views, the commands) and their status pieces.
tmux run-shell -b "'$DIR/bin/pitwall' plugin _load"
true # the plugin loaded; a switched-off feature above is not a failure
