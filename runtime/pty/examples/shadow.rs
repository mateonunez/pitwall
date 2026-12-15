//! Offline test driver. Accept synthetic facts only. No terminal access.
#[path = "../src/hooks.rs"]
mod hooks;

use pitwall_core::{Acknowledgement, Event, Lifecycle};
use serde::Deserialize;
use serde_json::json;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Step {
    event: String,
    session: String,
    turn: String,
}

fn main() {
    let steps: Vec<Step> = serde_json::from_reader(std::io::stdin()).unwrap();
    let mut lane = Lifecycle::new(String::new(), 0);
    for (time, step) in steps.iter().enumerate() {
        let now = time as u64;
        if step.event == "Read" {
            let result = lane.result().expect("missing result").to_owned();
            lane.acknowledge(Acknowledgement::Read, &result, now)
                .unwrap();
        } else {
            let event = match step.event.as_str() {
                "StopFailure" => Event::Failure,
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
                "request": lane.request(), "result": lane.result(),
                "result_failed": lane.result_failed(), "unread_failure": lane.unread() && lane.result_failed(),
            })
        );
    }
}
