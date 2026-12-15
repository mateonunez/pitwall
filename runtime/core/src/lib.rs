//! Deterministic lifecycle for one terminal binding. Adapters supply identity,
//! event time and ordering evidence, and own all persistence and terminal I/O.
#![forbid(unsafe_code)]

mod background;
pub use background::{TaskSnapshot, Watch};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Live,
    Idle,
    Working,
    Asking,
    Done,
    Gone,
}

impl State {
    pub fn label(self) -> &'static str {
        match self {
            Self::Live => "live",
            Self::Idle => "idle",
            Self::Working => "working",
            Self::Asking => "asking",
            Self::Done => "done",
            Self::Gone => "gone",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Event {
    Bind,
    Prompt,
    ToolStart,
    Tool,
    Permission,
    Stop,
    Failure(u64),
    IdleHint(u64),
    Interrupt,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Effect {
    Unchanged,
    Persist,
    RevokeAndPersist,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Acknowledgement {
    Read,
    Review,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Rejection {
    StaleResult,
    AlreadyRead,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Lifecycle {
    background: background::Background,
    session: String,
    state: State,
    since: u64,
    turn: String,
    order: Option<u64>,
    revision: u64,
    request: Option<String>,
    result: Option<String>,
    result_failed: bool,
    reviewed_at: Option<u64>,
}

impl Lifecycle {
    pub fn new(session: String, now: u64) -> Self {
        Self {
            background: Default::default(),
            session,
            state: State::Live,
            since: now,
            turn: String::new(),
            order: None,
            revision: 0,
            request: None,
            result: None,
            result_failed: false,
            reviewed_at: None,
        }
    }

    pub fn session(&self) -> &str {
        &self.session
    }
    pub fn state(&self) -> State {
        self.state
    }
    pub fn since(&self) -> u64 {
        self.since
    }
    pub fn request(&self) -> Option<&str> {
        self.request.as_deref()
    }
    pub fn result(&self) -> Option<&str> {
        self.result.as_deref()
    }
    pub fn result_failed(&self) -> bool {
        self.result_failed
    }
    pub fn reviewed_at(&self) -> Option<u64> {
        self.reviewed_at
    }
    pub fn unread(&self) -> bool {
        self.state == State::Done
    }

    fn set_state(&mut self, state: State, now: u64) {
        if self.state != state {
            self.state = state;
            self.since = now;
        }
        if state != State::Asking {
            self.request = None;
        }
    }

    /// Only the owner can declare a terminal gone. A delayed hook cannot reopen it.
    pub fn exit(&mut self, now: u64) {
        self.background = Default::default();
        self.set_state(State::Gone, now);
    }

    /// An order is comparable only within one session. A missing order permits
    /// an explicit prompt to start a turn, never a guess based on delivery time.
    #[must_use]
    pub fn apply(
        &mut self,
        event: Event,
        session: &str,
        turn: &str,
        order: Option<u64>,
        now: u64,
    ) -> Effect {
        use Effect::*;
        use Event::*;
        use State::*;
        if session.is_empty() || self.state == Gone {
            return Unchanged;
        }
        if event == Bind {
            if self.session != session {
                self.background.rebind();
                self.result = None;
                self.result_failed = false;
                self.reviewed_at = None;
                self.turn.clear();
                self.order = None;
                session.clone_into(&mut self.session);
                self.set_state(Idle, now);
                self.since = now;
                return RevokeAndPersist;
            }
            if self.state == Live {
                self.set_state(Idle, now);
                return Persist;
            }
            return Unchanged;
        }
        if self.session != session
            || (event == Permission && turn.is_empty() && !self.turn.is_empty())
        {
            return Unchanged;
        }
        let new_turn = !turn.is_empty() && turn != self.turn;
        if new_turn && !self.turn.is_empty() {
            match (self.order, order) {
                (Some(old), Some(new)) if new > old => {}
                (Some(_), Some(_)) => return Unchanged,
                _ if event == Prompt => {}
                _ => return Unchanged,
            }
        }
        if !turn.is_empty() && !new_turn && (event == Prompt || matches!(self.state, Done | Idle)) {
            return Unchanged;
        }
        let had_request = self.request.is_some();
        match event {
            Prompt => {
                self.background.begin();
                self.set_state(Working, now);
            }
            ToolStart
                if turn.is_empty()
                    && self.turn.is_empty()
                    && (self.state != Working || self.delegated() > 0) =>
            {
                self.background.begin();
                self.set_state(Working, now);
            }
            ToolStart | Tool if new_turn || self.state == Asking => self.set_state(Working, now),
            Permission => {
                // With no stable upstream request ID, a second permission
                // could be a different question. Never reuse input authority.
                self.set_state(Asking, now);
                self.since = now;
                self.revision += 1;
                self.request = Some(format!("{}.{}", self.since, self.revision));
            }
            // A failure is a terminal observation of running work. A delayed
            // failure must not discard a question awaiting a decision.
            Failure(generation) | IdleHint(generation)
                if self.state != Working || generation != self.foreground() =>
            {
                return Unchanged
            }
            Stop | IdleHint(_) if self.delegated() > 0 => return Unchanged,
            Stop | Failure(_) | IdleHint(_) if matches!(self.state, Working | Asking) => {
                self.result_failed = matches!(event, Failure(_));
                self.set_state(Done, now);
                self.revision += 1;
                self.result = Some(format!("{}:{}", self.since, self.revision));
                self.reviewed_at = None;
            }
            Interrupt if matches!(self.state, Working | Asking) => self.set_state(Idle, now),
            _ => return Unchanged,
        }
        if new_turn || event == Prompt {
            turn.clone_into(&mut self.turn);
            self.order = order;
        }
        if had_request || self.request.is_some() {
            RevokeAndPersist
        } else {
            Persist
        }
    }

    /// Acknowledging a previous result must not end a newer turn or question.
    pub fn acknowledge(
        &mut self,
        action: Acknowledgement,
        result: &str,
        now: u64,
    ) -> Result<(), Rejection> {
        if self.result() != Some(result) {
            return Err(Rejection::StaleResult);
        }
        if action == Acknowledgement::Read && !self.unread() {
            return Err(Rejection::AlreadyRead);
        }
        if self.unread() {
            self.set_state(State::Idle, now);
        }
        if action == Acknowledgement::Review {
            self.reviewed_at.get_or_insert(now);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::{Acknowledgement::*, Effect::*, Event::*, Rejection::*, *};

    #[test]
    fn unkeyed_tool_start_is_activity_but_a_late_finish_is_not() {
        let mut lane = Lifecycle::new("a".into(), 0);
        assert_eq!(lane.apply(Bind, "a", "", None, 1), Persist);
        assert_eq!(lane.apply(ToolStart, "a", "", None, 2), Persist);
        assert_eq!(lane.apply(ToolStart, "a", "", None, 3), Unchanged);
        assert_eq!(lane.since(), 2);
        assert_eq!(lane.apply(Stop, "a", "", None, 4), Persist);
        assert_eq!(lane.apply(Tool, "a", "", None, 5), Unchanged);
        assert!(lane.unread());
    }

    #[test]
    fn a_new_question_in_a_later_turn_restarts_the_wait() {
        let mut lane = Lifecycle::new("a".into(), 0);
        assert_eq!(
            lane.apply(Permission, "a", "x", Some(1), 2),
            RevokeAndPersist
        );
        assert_eq!(
            lane.apply(Permission, "a", "y", Some(2), 8),
            RevokeAndPersist
        );
        assert_eq!(lane.since(), 8);
        assert_eq!(lane.request(), Some("8.2"));
        assert_eq!(lane.apply(ToolStart, "a", "x", Some(1), 9), Unchanged);
        assert_eq!(lane.state(), State::Asking);
    }

    #[test]
    fn a_failure_belongs_to_the_result_until_it_is_replaced() {
        let mut lane = Lifecycle::new("a".into(), 0);
        assert_eq!(lane.apply(Prompt, "a", "", None, 1), Persist);
        assert_eq!(
            lane.apply(Failure(lane.foreground()), "a", "", None, 2),
            Persist
        );
        assert_eq!(lane.apply(Stop, "a", "", None, 3), Unchanged);
        assert!(lane.unread() && lane.result_failed());
        assert_eq!(lane.apply(Prompt, "a", "", None, 4), Persist);
        assert!(lane.result_failed() && !lane.unread());
        assert_eq!(lane.apply(Stop, "a", "", None, 5), Persist);
        assert!(lane.unread() && !lane.result_failed());
    }

    #[test]
    fn stale_ack_cannot_consume_a_result_from_the_same_second() {
        let mut lane = Lifecycle::new("a".into(), 5);
        for id in ["one", "two"] {
            assert_eq!(lane.apply(Prompt, "a", id, None, 5), Persist);
            assert_eq!(lane.apply(Stop, "a", id, None, 5), Persist);
        }
        assert_eq!(lane.acknowledge(Review, "5:1", 6), Err(StaleResult));
        assert!(lane.unread());
        assert_eq!(lane.acknowledge(Read, "5:2", 7), Ok(()));
        assert_eq!(lane.acknowledge(Read, "5:2", 8), Err(AlreadyRead));
        assert_eq!(lane.reviewed_at(), None);
        assert_eq!(lane.apply(Tool, "a", "two", None, 9), Unchanged);
        assert_eq!(lane.state(), State::Idle);
    }

    #[test]
    fn review_preserves_the_next_question_and_its_age() {
        let mut lane = Lifecycle::new("a".into(), 0);
        assert_eq!(lane.apply(Prompt, "a", "one", None, 1), Persist);
        assert_eq!(lane.apply(Stop, "a", "one", None, 2), Persist);
        assert_eq!(lane.apply(Permission, "a", "one", None, 3), Unchanged);
        assert_eq!(lane.apply(Prompt, "a", "two", None, 4), Persist);
        assert_eq!(
            lane.apply(Permission, "a", "two", None, 5),
            RevokeAndPersist
        );
        assert!(!lane.unread());
        for time in [6, 7] {
            assert_eq!(lane.acknowledge(Review, "2:1", time), Ok(()));
        }
        assert_eq!(lane.reviewed_at(), Some(6));
        assert_eq!(lane.request(), Some("5.2"));
        assert_eq!(lane.since(), 5);
        assert_eq!(lane.apply(Tool, "a", "two", None, 8), RevokeAndPersist);
    }

    #[test]
    fn ambiguous_order_and_foreign_events_cannot_dismiss_a_question() {
        let mut lane = Lifecycle::new("a".into(), 0);
        assert_eq!(
            lane.apply(Permission, "a", "x", Some(3), 1),
            RevokeAndPersist
        );
        for (session, turn, order) in [("a", "y", Some(3)), ("a", "y", None), ("b", "x", Some(3))] {
            assert_eq!(lane.apply(Stop, session, turn, order, 2), Unchanged);
        }
        assert_eq!(lane.request(), Some("1.1"));
        assert_eq!(
            lane.apply(Permission, "a", "x", Some(3), 3),
            RevokeAndPersist
        );
        assert_ne!(lane.request(), Some("1.1"));
        assert_eq!(lane.apply(Bind, "b", "", None, 4), RevokeAndPersist);
        assert_eq!(lane.request(), None);
        assert_eq!(lane.apply(Prompt, "a", "z", Some(4), 5), Unchanged);
        lane.exit(6);
        assert_eq!(lane.apply(Bind, "a", "", None, 7), Unchanged);
        assert_eq!(lane.state(), State::Gone);
    }
}
