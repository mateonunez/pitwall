//! Single-writer experiment for an explicitly marked, synthetic Codex pane.
//! The process owns the trace. Losing its binding or a write receipt ends the trial.
#[path = "../src/hooks.rs"]
mod hooks;

use pitwall_core::{Effect, Event, Lifecycle, State};
use std::io::{self, BufRead};
use std::process::Command;

const TARGET: &str = "#{pid}:#{start_time}:#{pane_id}:#{pane_pid}:#{pane_dead}:#{@pitwall_fixture}:#{@pitwall_session}:#{@pitwall_harness}";
const REVISION: &str = "#{@pitwall_state}:#{@pitwall_since}:#{@pitwall_turn}:#{@pitwall_request}:#{@pitwall_review_generation}";

fn main() -> Result<(), &'static str> {
    let args: Vec<_> = std::env::args().collect();
    let [_, socket, pane] = args.as_slice() else {
        return Err("expected test socket and pane");
    };
    if !socket.starts_with("/tmp/pw-shadow-")
        || !socket.ends_with("/tmux")
        || socket.contains("/../")
        || !pane.starts_with('%')
        || pane.len() < 2
        || !pane[1..].bytes().all(|c| c.is_ascii_digit())
    {
        return Err("invalid test target");
    }
    let tmux = |args: &[&str]| {
        let out = Command::new("tmux")
            .args(["-S", socket])
            .args(args)
            .output()
            .map_err(|_| "tmux unavailable")?;
        if !out.status.success() {
            return Err("tmux failed");
        }
        String::from_utf8(out.stdout)
            .map(|s| s.trim_end().to_owned())
            .map_err(|_| "invalid receipt")
    };
    let snapshot = tmux(&["display", "-pt", pane, &format!("{TARGET}|{REVISION}")])?;
    let (target, initial) = snapshot.split_once('|').ok_or("missing snapshot")?;
    if initial != "idle:1:::"
        || !target.ends_with(":0:v1:fixture:codex")
        || !target
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"%:".contains(&c))
    {
        return Err("incompatible fixture");
    }
    // A cold writer may only take a fresh pane. Never infer ownership of a live turn.
    let mut revision = initial.to_owned();
    let mut lane = Lifecycle::new("fixture".into(), 1);
    let _ = lane.apply(Event::Bind, "fixture", "", None, 1);
    let mut result = String::new();
    for (index, line) in io::stdin().lock().lines().enumerate() {
        let line = line.map_err(|_| "lost input")?;
        let (name, turn) = line.split_once(' ').ok_or("invalid event")?;
        let event = hooks::hook_event(name).ok_or("unsupported event")?;
        let order = hooks::turn_millis(turn).ok_or("invalid turn")?;
        let effect = lane.apply(event, "fixture", turn, Some(order), index as u64 + 2);
        if effect != Effect::Unchanged {
            let state = lane.state().label();
            let since = lane.since();
            let closed = if matches!(lane.state(), State::Done | State::Idle) {
                "!"
            } else {
                ""
            };
            let request = lane.request().unwrap_or("");
            let mut update = format!(
                "set -pt {pane} @pitwall_state {state}; set -pt {pane} @pitwall_since {since}; \
                 set -pt {pane} @pitwall_turn '{closed}{turn}'; set -pt {pane} @pitwall_request '{request}'; \
                 set -put {pane} @pitwall_question; set -put {pane} @pitwall_choices; set -put {pane} @pitwall_urgent; "
            );
            if lane.unread() {
                result = (index + 1).to_string();
                update.push_str(&format!(
                    "set -pt {pane} @pitwall_review_generation {result}; set -pt {pane} @pitwall_result_since {since}; \
                     set -pt {pane} @pitwall_result_session fixture; set -pt {pane} @pitwall_result_outcome done; "
                ));
            }
            update.push_str("display -p applied");
            let guard = format!("#{{&&:#{{==:{TARGET},{target}}},#{{==:{REVISION},{revision}}}}}");
            if tmux(&["if-shell", "-F", "-t", pane, &guard, &update])? != "applied" {
                return Err("stale or uncertain write");
            }
            revision = format!("{state}:{since}:{closed}{turn}:{request}:{result}");
        }
        println!("{}", lane.state().label());
    }
    Ok(())
}
