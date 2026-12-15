use pitwall_core::Event;

pub(crate) fn is_session(value: &str) -> bool {
    value.len() == 36
        && value.bytes().enumerate().all(|(index, ch)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                ch == b'-'
            } else {
                ch.is_ascii_hexdigit()
            }
        })
}

// Codex goal continuations can start with a tool hook instead of a prompt.
pub(crate) fn turn_millis(turn: &str) -> Option<u64> {
    if !is_session(turn)
        || turn.as_bytes()[14] != b'7'
        || !matches!(turn.as_bytes()[19], b'8' | b'9' | b'a' | b'A' | b'b' | b'B')
    {
        return None;
    }
    u64::from_str_radix(&turn[..13].replace('-', ""), 16).ok()
}

pub(crate) fn hook_event(name: &str) -> Option<Event> {
    Some(match name {
        "SessionStart" => Event::Bind,
        "UserPromptSubmit" => Event::Prompt,
        "PreToolUse" => Event::ToolStart,
        "PostToolUse" => Event::Tool,
        "PermissionRequest" => Event::Permission,
        "Stop" => Event::Stop,
        "Interrupt" => Event::Interrupt,
        _ => return None,
    })
}
