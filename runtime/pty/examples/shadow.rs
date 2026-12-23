//! Offline test driver. Accept synthetic facts only. No terminal access.
#[path = "../src/hooks.rs"]
mod hooks;

use pitwall_core::{Acknowledgement, Event, Lifecycle, TaskSnapshot, Watch};
use serde::Deserialize;
use serde_json::json;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Step {
    event: String,
    session: String,
    turn: String,
    tasks: Option<Tasks>,
    child: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tasks {
    delegates: Vec<String>,
    monitors: Vec<String>,
    waits: usize,
}

fn main() {
    let steps: Vec<Step> = serde_json::from_reader(std::io::stdin()).unwrap();
    let mut lane = Lifecycle::new(String::new(), 0);
    let mut now = 0;
    for step in steps {
        now += 1;
        if step.event == "Expire" {
            now += 1800;
        } else if step.tasks.is_some() || step.child.is_some() {
            let tasks = step.tasks.map(|mut tasks| {
                tasks.monitors.sort();
                let watch = (!tasks.monitors.is_empty()).then(|| Watch {
                    key: tasks.monitors.join("+"),
                    count: tasks.monitors.len(),
                    deadline: now + 1800,
                });
                TaskSnapshot {
                    delegates: tasks.delegates,
                    watch,
                    shell_watches: tasks.waits,
                }
            });
            let _ = lane.observe_stop(
                &step.session,
                lane.foreground(),
                step.child.as_deref(),
                tasks,
                now,
            );
        } else if step.event == "Read" {
            let result = lane.result().expect("missing result").to_owned();
            lane.acknowledge(Acknowledgement::Read, &result, now)
                .unwrap();
        } else {
            let event = match step.event.as_str() {
                "StopFailure" => Event::Failure(lane.foreground()),
                "Notification" => Event::IdleHint(lane.foreground()),
                name => hooks::hook_event(name).expect("unknown event"),
            };
            let _ = lane.apply(
                event,
                &step.session,
                &step.turn,
                hooks::turn_millis(&step.turn),
                now,
            );
        }
        println!(
            "{}",
            json!({
                "state": lane.state().label(), "unread": lane.unread(), "session":lane.session(),
                "delegates": lane.delegated(), "monitors": lane.monitors(now),
                "request": lane.request(), "result": lane.result(),
                "result_failed": lane.result_failed(), "unread_failure": lane.unread() && lane.result_failed(),
            })
        );
    }
}
