# Local counts of feature use and changes to saved lane records.
FEATURE_DIR=${XDG_STATE_HOME:-$HOME/.local/state}/pitwall/features
FEATURE_CATALOG='answer branch-diff close-lane copy-resume dashboard diff favorite filter-needs-you filter-unread interrupt island-jump island-jump-failed island-open island-refresh island-resume-failed island-resume-requested island-search lane-list lane-search lane-search-open lane-search-open-up-to-5s lane-search-open-6-to-15s lane-search-open-over-15s lane-stats mark-read monitor-detected monitor-expired monitor-finished monitor-exit-expired monitor-exit-finished monitor-exit-session monitor-exit-snapshot move new-agent new-worktree next open-lazygit open-nvim open-pr page-navigation pty-asking pty-attach pty-busy pty-dashboard pty-detach pty-done pty-exit pty-favorite pty-idle pty-mark-read pty-resize pty-resume pty-search pty-start pty-working read-output rename-lane restart-lane restore restore-attempt restore-autosave restore-confirmed restore-empty restore-expired restore-failed restore-lane restore-picker restore-unavailable restore-unconfirmed review-ack review-ack-setting-10s review-ack-setting-other review-ack-delay-up-to-10s review-ack-delay-11-to-30s review-ack-delay-31-to-120s review-ack-delay-over-120s search search-output select-lanes send undo-move usage visit-lane visit-workspace web-restore-rejected web-restore-requested web-restore-unconfirmed web-start-rejected web-start-requested web-start-unconfirmed workspace-close workspace-create workspace-recipe-run workspace-recipe-save workspace-rename worktree-done'

# Locale ranges such as [a-z] can include uppercase letters on macOS.
valid_feature_id() {
  case $1 in '' | -* | *[!abcdefghijklmnopqrstuvwxyz0123456789-]*) return 1 ;; esac
  return 0
}

feature_use() (
  [ "${PITWALL_FEATURE_USAGE:-on}" != off ] || return 0
  # Island can use the default tmux socket without being launched from inside tmux.
  [ -z "${TMUX:-}${PITWALL_FROM_ISLAND:-}" ] || [ "$(tmux show -gqv @pitwall-feature-usage 2>/dev/null)" != off ] || return 0
  valid_feature_id "$1" || return 0
  if [ "$#" -eq 2 ]; then
    [ "${#1}" -le 64 ] || return 0
    case $2 in view | action | command) ;; *) return 0 ;; esac
    feature=plugin.$1.$2
  else
    case " $FEATURE_CATALOG " in *" $1 "*) feature=$1 ;; *) return 0 ;; esac
  fi
  now_epoch=$(date -u +%s) || return 0
  umask 077
  [ -d "$FEATURE_DIR" ] || mkdir -p "$FEATURE_DIR" || return 0
  pending=${PITWALL_FEATURE_COUNT:-1}
  case $pending in '' | *[!0-9]*) return 0 ;; esac
  [ "$pending" -le 100000 ] || return 0
  while [ "$pending" -gt 0 ]; do
    printf '%s\n' "$feature"
    pending=$((pending - 1))
  done >>"$FEATURE_DIR/$((now_epoch / 86400)).log"
) 2>/dev/null || true

feature_report() (
  [ "$#" -eq 0 ] || { echo "usage: pitwall features" >&2; return 1; }
  today=$(date -u +%s) || return 1
  set --
  for file in "$FEATURE_DIR"/*.log; do [ -f "$file" ] && [ -r "$file" ] && set -- "$@" "$file"; done
  printf '%-35s %8s %8s %8s\n' FEATURE '7 DAYS' '30 DAYS' TOTAL
  LC_ALL=C FEATURE_INDEX="$PINDEX" awk -v catalog="$FEATURE_CATALOG" -v today="$((today / 86400))" '
    function plugin(id) { return id ~ /^[a-z0-9][a-z0-9-]*$/ && length(id) <= 64 }
    BEGIN {
      index_file = ENVIRON["FEATURE_INDEX"]
      n = split(catalog, names, " ")
      for (i = 1; i <= n; i++) known[names[i]] = 1
      while ((getline line < index_file) > 0) {
        split(line, p, "\t")
        if (!plugin(p[1])) continue
        if (p[5] != "" && p[5] != "-") {
          known["plugin." p[1] ".view"] = 1
          known["plugin." p[1] ".action"] = 1
        }
        if (p[6] != "" && p[6] != "-") known["plugin." p[1] ".command"] = 1
      }
      close(index_file)
    }
    FNR == 1 {
      day = FILENAME
      sub(/^.*\//, "", day)
      sub(/\.log$/, "", day)
      valid = (day ~ /^[0-9]+$/ && day + 0 <= today)
      age = today - day
    }
    valid && (($0 in known) || $0 == "inbox" || ($0 ~ /^plugin\.[a-z0-9][a-z0-9-]*\.(view|action|command)$/ && length($0) <= 79)) {
      total[$0]++
      if (age < 7) week[$0]++
      if (age < 30) month[$0]++
    }
    END {
      for (f in total) known[f] = 1
      for (f in known) printf "%-35s %8d %8d %8d\n", f, week[f], month[f], total[f]
    }
  ' "$@" </dev/null | LC_ALL=C sort -k3,3nr -k4,4nr -k1,1
)
