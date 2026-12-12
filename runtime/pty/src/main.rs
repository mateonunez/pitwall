use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use portable_pty::{native_pty_system, CommandBuilder, PtySize};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const TIMEOUT: Duration = Duration::from_millis(650);
const TICK: Duration = Duration::from_millis(250);
const CONTROL_LEASE: Duration = Duration::from_secs(5);
const MEMORY_ROWS: usize = 160;
const PROMPT_LIMIT: usize = 4096;

#[derive(Default, Deserialize)]
#[serde(default)]
struct Request {
    op: String,
    stream: String,
    text: String,
    request: Option<String>,
    result: String,
    event: String,
    session: String,
    turn: String,
    cols: u16,
    rows: u16,
    favorite: bool,
    literal: bool,
}

#[derive(Serialize)]
struct Status {
    state: &'static str,
    session: String,
    since: u64,
    request: Option<String>,
    result: Option<String>,
    reviewed_at: Option<u64>,
    unread: bool,
    favorite: bool,
    exited: bool,
    #[serde(skip)]
    turn: String,
    #[serde(skip)]
    revision: u64,
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn is_session(value: &str) -> bool {
    value.len() == 36
        && value.bytes().enumerate().all(|(index, ch)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                ch == b'-'
            } else {
                ch.is_ascii_hexdigit()
            }
        })
}

impl Status {
    fn new(session: String) -> Self {
        Self {
            state: "live",
            session,
            since: now(),
            request: None,
            result: None,
            reviewed_at: None,
            unread: false,
            favorite: false,
            exited: false,
            turn: String::new(),
            revision: 0,
        }
    }

    fn set_state(&mut self, state: &'static str) {
        if self.state != state {
            self.state = state;
            self.since = now();
        }
        if state != "asking" {
            self.request = None;
        }
    }

    fn event(&mut self, request: &Request) -> bool {
        if !is_session(&request.session) {
            return false;
        }
        if request.event == "SessionStart" {
            if self.session != request.session {
                self.result = None;
                self.unread = false;
                self.reviewed_at = None;
                self.turn.clear();
                self.session.clone_from(&request.session);
                self.set_state("idle");
                return true;
            }
            if self.state == "live" {
                self.set_state("idle");
                return true;
            }
            return false;
        }
        if request.session != self.session {
            return false;
        }
        if request.event == "UserPromptSubmit" {
            self.turn.clone_from(&request.turn);
            self.set_state("working");
            return true;
        }
        if !self.turn.is_empty() && !request.turn.is_empty() && request.turn != self.turn {
            return false;
        }
        match request.event.as_str() {
            "PreToolUse" | "PostToolUse" if self.state == "asking" => self.set_state("working"),
            "PermissionRequest" => {
                self.set_state("asking");
                self.revision += 1;
                self.request = Some(format!("{}.{}", self.since, self.revision));
            }
            "Stop" if matches!(self.state, "working" | "asking") => {
                self.set_state("done");
                self.revision += 1;
                self.result = Some(format!("{}:{}", self.since, self.revision));
                self.unread = true;
                self.reviewed_at = None;
            }
            "Interrupt" if matches!(self.state, "working" | "asking") => self.set_state("idle"),
            _ => return false,
        }
        true
    }

    fn persist(&self, path: &Path) -> Result<()> {
        let temp = path.with_extension("tmp");
        fs::write(&temp, serde_json::to_vec(self)?)?;
        fs::rename(temp, path)?;
        Ok(())
    }
}

fn frame(screen: &vt100::Screen) -> Value {
    let (rows, cols) = screen.size();
    let (y, x) = screen.cursor_position();
    // Only the emulator's own screen encoding is returned. Never forward device queries or raw PTY output.
    let formatted = screen.contents_formatted();
    json!({
        "rows": rows, "cols": cols, "x": x.min(cols - 1), "y": y.min(rows - 1),
        "cursor": !screen.hide_cursor(), "cursorKeys": screen.application_cursor(),
        "keypad": screen.application_keypad(), "bracketedPaste": screen.bracketed_paste(),
        "screen": String::from_utf8_lossy(&formatted), "pty": true,
    })
}

fn preview(screen: &mut vt100::Screen) -> Value {
    screen.set_scrollback(MEMORY_ROWS);
    let mut output = String::new();
    while screen.scrollback() != 0 {
        let count = screen.scrollback().min(usize::from(screen.size().0));
        for row in screen.rows(0, screen.size().1).take(count) {
            output.push_str(row.trim_end());
            output.push('\n');
        }
        screen.set_scrollback(screen.scrollback() - count);
    }
    output.push_str(&screen.contents());
    let start = output.len().saturating_sub(65536);
    let start = (start..=output.len())
        .find(|&index| output.is_char_boundary(index))
        .unwrap_or(0);
    json!({"output": &output[start..]})
}

fn send(stream: &mut UnixStream, message: &Value) -> Result<()> {
    let mut bytes = serde_json::to_vec(message)?;
    bytes.push(b'\n');
    stream.write_all(&bytes)?;
    Ok(())
}

fn recv(stream: &UnixStream) -> Result<Request> {
    // BSD can inherit nonblocking mode from the listener. Bound the complete request with socket timeouts.
    stream.set_nonblocking(false)?;
    stream.set_read_timeout(Some(TIMEOUT))?;
    stream.set_write_timeout(Some(TIMEOUT))?;
    let mut line = Vec::new();
    BufReader::new(stream.take(8193)).read_until(b'\n', &mut line)?;
    if line.len() > 8192 || line.last() != Some(&b'\n') {
        return Err("invalid terminal request".into());
    }
    Ok(serde_json::from_slice(&line)?)
}

fn ready(fd: libc::c_int, flags: libc::c_short) -> io::Result<bool> {
    let mut event = libc::pollfd {
        fd,
        events: flags,
        revents: 0,
    };
    // SAFETY: the live descriptor and initialized poll descriptor outlive this call.
    let result = unsafe { libc::poll(&mut event, 1, TICK.as_millis() as libc::c_int) };
    if result < 0 {
        let error = io::Error::last_os_error();
        if error.kind() == io::ErrorKind::Interrupted {
            return Ok(false);
        }
        return Err(error);
    }
    Ok(result != 0)
}

fn nonblocking(fd: libc::c_int) -> io::Result<()> {
    // SAFETY: fcntl is called with the appropriate arguments for a live PTY descriptor.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 || unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

struct Host {
    status: Status,
    controller: Option<(String, Instant)>,
    path: PathBuf,
    master: Box<dyn portable_pty::MasterPty + Send>,
    writer: Box<dyn Write + Send>,
    parser: Arc<Mutex<vt100::Parser>>,
}

impl Host {
    fn handle(&mut self, request: Request) -> Result<Value> {
        if !matches!(request.op.as_str(), "status" | "event")
            && request.session != self.status.session
        {
            return Err("agent session changed".into());
        }
        if self
            .controller
            .as_ref()
            .is_some_and(|(_, expiry)| Instant::now() >= *expiry)
        {
            self.controller = None;
        }
        let owns_terminal = self
            .controller
            .as_ref()
            .is_some_and(|(token, _)| *token == request.stream);
        match request.op.as_str() {
            "status" => return Ok(serde_json::to_value(&self.status)?),
            "event" => {
                let binding = (self.status.session.clone(), self.status.request.clone());
                if self.status.event(&request) {
                    if binding != (self.status.session.clone(), self.status.request.clone()) {
                        self.controller = None;
                    }
                    self.status.persist(&self.path)?;
                }
            }
            "attach" if request.request == self.status.request && request.stream.len() == 43 => {
                if self.controller.is_some() && !owns_terminal {
                    return Ok(json!({"busy": true}));
                }
                self.controller = Some((request.stream, Instant::now() + CONTROL_LEASE));
            }
            "detach" => {
                if owns_terminal {
                    self.controller = None;
                }
            }
            "takeover" => self.controller = None,
            "frame" | "input" | "resize" => {
                if request.request != self.status.request || !owns_terminal {
                    return Err("local terminal control changed".into());
                }
                self.controller = Some((request.stream, Instant::now() + CONTROL_LEASE));
                let mut parser = self
                    .parser
                    .lock()
                    .map_err(|_| "terminal screen unavailable")?;
                match request.op.as_str() {
                    "frame" => return Ok(frame(parser.screen())),
                    "input" if !request.text.is_empty() && request.text.len() <= 1036 => {
                        if request.literal && !parser.screen().bracketed_paste() {
                            return Err("the terminal does not accept bracketed paste".into());
                        }
                        self.writer.write_all(request.text.as_bytes())?;
                    }
                    "resize"
                        if (24..=180).contains(&request.cols)
                            && (8..=64).contains(&request.rows) =>
                    {
                        let size = PtySize {
                            rows: request.rows,
                            cols: request.cols,
                            pixel_width: 0,
                            pixel_height: 0,
                        };
                        self.master.resize(size)?;
                        parser.screen_mut().set_size(size.rows, size.cols);
                    }
                    _ => return Err("invalid terminal action".into()),
                }
            }
            "preview" => {
                return Ok(preview(
                    self.parser
                        .lock()
                        .map_err(|_| "terminal screen unavailable")?
                        .screen_mut(),
                ))
            }
            "favorite" => {
                self.status.favorite = request.favorite;
                self.status.persist(&self.path)?;
            }
            "read" | "review" if self.status.result.as_deref() == Some(request.result.as_str()) => {
                if request.op == "read" && !self.status.unread {
                    return Err("result already read".into());
                }
                self.status.unread = false;
                if self.status.state == "done" {
                    self.status.set_state("idle");
                }
                if request.op == "review" && self.status.reviewed_at.is_none() {
                    self.status.reviewed_at = Some(now());
                }
                self.status.persist(&self.path)?;
            }
            _ => return Err("invalid terminal action".into()),
        }
        Ok(json!({}))
    }
}

fn serve(
    socket: &Path,
    status_path: &Path,
    executable: &Path,
    folder: &Path,
    session: &str,
) -> Result<()> {
    if !session.is_empty() && !is_session(session) {
        return Err("invalid Codex session".into());
    }
    let prompt = read_launch_prompt()?;
    if !session.is_empty() && !prompt.is_empty() {
        return Err("initial prompts require a new session".into());
    }
    let shutdown = Arc::new(AtomicBool::new(false));
    signal_hook::flag::register(libc::SIGTERM, shutdown.clone())?;
    signal_hook::flag::register(libc::SIGINT, shutdown.clone())?;
    let listener = UnixListener::bind(socket)?;
    let _cleanup = SocketPath(socket);
    fs::set_permissions(socket, fs::Permissions::from_mode(0o600))?;
    listener.set_nonblocking(true)?;

    let size = PtySize {
        rows: 26,
        cols: 92,
        pixel_width: 0,
        pixel_height: 0,
    };
    let pair = native_pty_system().openpty(size)?;
    let fd = pair
        .master
        .as_raw_fd()
        .ok_or("PTY descriptor unavailable")?;
    nonblocking(fd)?;
    let mut reader = pair.master.try_clone_reader()?;
    let mut command = CommandBuilder::new(executable.as_os_str());
    command.cwd(folder);
    command.env_remove("TMUX");
    command.env_remove("TMUX_PANE");
    command.env("TERM", "xterm-256color");
    command.env("PITWALL_PTY_SOCKET", socket.as_os_str());
    command.env("PITWALL_PTY_HOST", env::current_exe()?.as_os_str());
    // Codex hooks need this lane's environment, even when a shared daemon is already running.
    command.arg("--no-daemon");
    if !session.is_empty() {
        command.arg("resume");
        command.arg(session);
    } else if !prompt.is_empty() {
        command.arg("--");
        command.arg(prompt);
    }
    let mut host = Host {
        status: Status::new(session.to_owned()),
        controller: None,
        path: status_path.to_owned(),
        writer: pair.master.take_writer()?,
        master: pair.master,
        parser: Arc::new(Mutex::new(vt100::Parser::new(
            size.rows,
            size.cols,
            MEMORY_ROWS,
        ))),
    };
    let mut child = pair.slave.spawn_command(command)?;
    drop(pair.slave);
    let parser = host.parser.clone();
    let stop_output = shutdown.clone();
    let output = std::thread::spawn(move || {
        let mut bytes = [0; 8192];
        while !stop_output.load(Ordering::Relaxed) {
            match reader.read(&mut bytes) {
                Ok(0) => break,
                Ok(count) => {
                    let Ok(mut parser) = parser.lock() else { break };
                    parser.process(&bytes[..count]);
                }
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                    if ready(fd, libc::POLLIN).is_err() {
                        break;
                    }
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
        }
    });
    let result = (|| -> Result<()> {
        host.status.persist(status_path)?;
        while !shutdown.load(Ordering::Relaxed) {
            if child.try_wait()?.is_some() {
                break;
            }
            if !ready(std::os::fd::AsRawFd::as_raw_fd(&listener), libc::POLLIN)? {
                continue;
            }
            if let Ok((mut client, _)) = listener.accept() {
                let response = match recv(&client).and_then(|request| host.handle(request)) {
                    Ok(value) => json!({"ok": true, "data": value}),
                    Err(error) => json!({"ok": false, "error": error.to_string()}),
                };
                let _ = send(&mut client, &response);
            }
        }
        Ok(())
    })();
    // Reap the owned process even if it ignores a hangup during host shutdown.
    if child.try_wait()?.is_none() {
        let _ = child.kill();
        let deadline = std::time::Instant::now() + Duration::from_secs(2);
        while child.try_wait()?.is_none() {
            if std::time::Instant::now() >= deadline {
                if let Some(pid) = child.process_id() {
                    // SAFETY: this PID belongs to our child, which has not been reaped.
                    unsafe { libc::kill(pid as libc::pid_t, libc::SIGKILL) };
                }
                let _ = child.wait();
                break;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
    }
    shutdown.store(true, Ordering::Relaxed);
    let _ = output.join();
    host.status.exited = true;
    host.status.set_state("gone");
    host.status.persist(status_path)?;
    result
}

fn read_launch_prompt() -> Result<String> {
    // JSON in the pipe distinguishes the full prompt from an interrupted write.
    let limit = PROMPT_LIMIT * 6 + 2;
    let mut bytes = Vec::new();
    io::stdin()
        .take((limit + 1) as u64)
        .read_to_end(&mut bytes)?;
    if bytes.is_empty() {
        return Ok(String::new());
    }
    if bytes.len() > limit {
        return Err("invalid launch prompt".into());
    }
    let prompt: String = serde_json::from_slice(&bytes)?;
    if prompt.chars().count() > PROMPT_LIMIT || prompt.contains('\0') {
        return Err("invalid launch prompt".into());
    }
    Ok(prompt)
}

struct SocketPath<'a>(&'a Path);

impl Drop for SocketPath<'_> {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0);
    }
}

fn hook(socket: &Path, event: &str, session: &str, turn: &str) -> Result<()> {
    let mut stream = UnixStream::connect(socket)?;
    stream.set_write_timeout(Some(TIMEOUT))?;
    stream.set_read_timeout(Some(TIMEOUT))?;
    send(
        &mut stream,
        &json!({"op": "event", "event": event, "session": session, "turn": turn}),
    )?;
    stream.shutdown(std::net::Shutdown::Write)?;
    let mut response = Vec::new();
    BufReader::new(stream.take(512)).read_until(b'\n', &mut response)?;
    let result: Value = serde_json::from_slice(&response)?;
    if result["ok"] != true {
        return Err(result["error"]
            .as_str()
            .unwrap_or("event rejected")
            .to_owned()
            .into());
    }
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [op, socket, status, executable, folder, session] if op == "serve" => serve(
            Path::new(socket),
            Path::new(status),
            Path::new(executable),
            Path::new(folder),
            session,
        ),
        [op, socket, event, session, turn] if op == "event" => {
            hook(Path::new(socket), event, session, turn)
        }
        _ => Err("expected serve or event".into()),
    }
}
