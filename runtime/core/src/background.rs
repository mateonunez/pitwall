//! Background observations belong to one foreground generation. Adapters resolve
//! ownership, classify tasks and supply the native watch deadline in epoch seconds.
use crate::{Effect, Event, Lifecycle, State};
use std::collections::BTreeSet;

#[derive(Debug, Default, PartialEq, Eq)]
pub struct TaskSnapshot {
    /// An empty ID represents one unnamed active child.
    pub delegates: Vec<String>,
    /// Stable source and task identity. A changed set starts a new watch.
    pub watch: Option<Watch>,
    pub shell_watches: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Watch {
    pub key: String,
    pub count: usize,
    pub deadline: u64,
}

#[derive(Debug, Default, PartialEq, Eq)]
pub(super) struct Background {
    generation: u64,
    delegates: Vec<String>,
    finished: BTreeSet<String>,
    watch: Option<Watch>,
    shell_watches: usize,
}

impl Background {
    pub(super) fn rebind(&mut self) {
        *self = Self {
            generation: self.generation + 1,
            ..Self::default()
        };
    }

    pub(super) fn begin(&mut self) {
        self.generation += 1;
        self.delegates.clear();
        self.finished.clear();
    }
}

impl Lifecycle {
    pub fn foreground(&self) -> u64 {
        self.background.generation
    }

    pub fn delegated(&self) -> usize {
        self.background.delegates.len()
    }

    pub fn monitors(&self, now: u64) -> usize {
        let bg = &self.background;
        bg.shell_watches
            + bg.watch
                .as_ref()
                .filter(|w| w.deadline > now)
                .map_or(0, |w| w.count)
    }

    /// The caller captures the generation before reading the task snapshot.
    /// No snapshot means unknown. An empty snapshot positively reports no tasks.
    #[must_use]
    pub fn observe_stop(
        &mut self,
        session: &str,
        generation: u64,
        child: Option<&str>,
        tasks: Option<TaskSnapshot>,
        now: u64,
    ) -> Effect {
        use Effect::*;
        if session.is_empty()
            || self.session != session
            || self.state == State::Gone
            || generation != self.foreground()
            || !self.turn.is_empty()
        {
            return Unchanged;
        }
        let bg = &mut self.background;
        let mut changed = false;
        if let Some(id) = child {
            if self.state != State::Working {
                return Unchanged;
            }
            if !bg.delegates.is_empty()
                && (id.is_empty()
                    || (bg.delegates.iter().any(|d| !d.is_empty())
                        && !bg.delegates.iter().any(|d| d == id)))
            {
                return Unchanged;
            }
            // A child can finish before the parent's first snapshot arrives.
            if !id.is_empty() && (bg.delegates.is_empty() || bg.delegates.iter().any(|d| d == id)) {
                changed = bg.finished.insert(id.to_owned());
            }
            if bg.delegates.is_empty() || tasks.is_none() {
                return if changed { Persist } else { Unchanged };
            }
        }
        if let Some(mut snapshot) = tasks {
            snapshot.delegates.retain(|d| !bg.finished.contains(d));
            // An unverified child cannot retire an anonymous group. A full
            // list of the same size can supply the missing names.
            let previous = &bg.delegates;
            let remaining = &snapshot.delegates;
            if child.is_some()
                && (remaining.len() > previous.len()
                    || (previous.iter().all(String::is_empty)
                        && (remaining.len() != previous.len()
                            || remaining.iter().any(String::is_empty)))
                    || (previous.iter().any(String::is_empty)
                        && remaining.len() + 1 < previous.len()))
            {
                return if changed { Persist } else { Unchanged };
            }
            // Replaying the same watch must not extend or revive it.
            if bg.watch.as_ref().map(|w| &w.key) != snapshot.watch.as_ref().map(|w| &w.key) {
                bg.watch = snapshot.watch;
                changed = true;
            }
            changed |=
                bg.shell_watches != snapshot.shell_watches || bg.delegates != snapshot.delegates;
            bg.shell_watches = snapshot.shell_watches;
            bg.delegates = snapshot.delegates;
        }
        if !bg.delegates.is_empty() {
            if self.state != State::Working {
                let revoke = self.request.is_some();
                self.set_state(State::Working, now);
                return if revoke { RevokeAndPersist } else { Persist };
            }
        } else {
            let effect = self.apply(Event::Stop, session, "", None, now);
            if effect != Unchanged {
                return effect;
            }
        }
        if changed {
            Persist
        } else {
            Unchanged
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use Effect::*;

    #[test]
    fn old_snapshot_cannot_finish_a_new_turn_in_the_same_second() {
        let mut lane = Lifecycle::new("agent".into(), 1);
        assert_eq!(lane.apply(Event::Prompt, "agent", "", None, 2), Persist);
        let old = lane.foreground();
        assert_eq!(lane.apply(Event::Prompt, "agent", "", None, 2), Persist);
        assert_eq!(
            lane.observe_stop("agent", old, None, Some(TaskSnapshot::default()), 3),
            Unchanged
        );
        assert_eq!(
            lane.apply(Event::IdleHint(old), "agent", "", None, 3),
            Unchanged
        );
        assert_eq!(
            lane.apply(Event::Failure(old), "agent", "", None, 3),
            Unchanged
        );
        assert_eq!(lane.state(), State::Working);
        assert_eq!(
            lane.observe_stop("other", lane.foreground(), None, None, 3),
            Unchanged
        );
    }

    #[test]
    fn rebinding_the_same_conversation_cannot_reuse_a_generation() {
        let mut lane = Lifecycle::new("agent".into(), 1);
        assert_eq!(lane.apply(Event::Prompt, "agent", "", None, 2), Persist);
        let old = lane.foreground();
        for session in ["other", "agent"] {
            assert_eq!(
                lane.apply(Event::Bind, session, "", None, 3),
                RevokeAndPersist
            );
        }
        assert_eq!(lane.apply(Event::Prompt, "agent", "", None, 4), Persist);
        assert_eq!(lane.observe_stop("agent", old, None, None, 5), Unchanged);
        assert_eq!(lane.state(), State::Working);
    }

    #[test]
    fn a_replayed_watch_expires_but_an_independent_shell_wait_survives() {
        let mut lane = Lifecycle::new("agent".into(), 1);
        assert_eq!(lane.apply(Event::Prompt, "agent", "", None, 2), Persist);
        let snapshot = |deadline| {
            Some(TaskSnapshot {
                shell_watches: 1,
                watch: Some(Watch {
                    key: "source:job".into(),
                    count: 1,
                    deadline,
                }),
                ..Default::default()
            })
        };
        let generation = lane.foreground();
        assert_eq!(
            lane.observe_stop("agent", generation, None, snapshot(10), 3),
            Persist
        );
        assert_eq!(lane.monitors(9), 2);
        assert_eq!(
            lane.observe_stop("agent", generation, None, snapshot(20), 11),
            Unchanged
        );
        assert_eq!(lane.monitors(11), 1);
        assert!(lane.unread());
        assert_eq!(
            lane.apply(Event::Bind, "other", "", None, 12),
            RevokeAndPersist
        );
        assert_eq!(lane.monitors(12), 0);
    }
}
