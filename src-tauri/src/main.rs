#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod app_update;
#[cfg(windows)]
mod window_frame;

use std::{
    env, fs,
    io::{self, BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicU16, Ordering},
        mpsc, Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
#[cfg(not(windows))]
use tauri::webview::PageLoadEvent;
use tauri::{webview::NewWindowResponse, Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};

// Only the process started by this window belongs to us. Closing stdin also
// releases the Python server if the host exits before the normal shutdown path.
#[derive(Default)]
struct Service {
    child: Mutex<Option<Child>>,
    control: Mutex<Option<UpdateControl>>,
}

// Update protocol (ASCII lines, flush each reply): PREPARE_UPDATE <decimal id>
// -> SIGNAL_LEDGER_UPDATE=<id>:READY or SIGNAL_LEDGER_UPDATE=<id>:BUSY.
// READY reserves the idle engine under its lock for 10s. Only the matching
// READY within 4s authorizes closing stdin; a lost answer expires harmlessly.
struct UpdateControl {
    sequence: u64,
    replies: mpsc::Receiver<String>,
}

impl UpdateControl {
    fn new(stdout: impl Read + Send + 'static) -> Self {
        let (tx, replies) = mpsc::sync_channel(4);
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut line = String::new();
                if reader.by_ref().take(128).read_line(&mut line).is_err() || !line.ends_with('\n')
                {
                    return;
                }
                if tx
                    .send(line.trim_end_matches(['\r', '\n']).to_owned())
                    .is_err()
                {
                    return;
                }
            }
        });
        Self {
            sequence: 0,
            replies,
        }
    }

    fn reserve(&mut self, stdin: &mut impl Write, timeout: Duration) -> io::Result<bool> {
        self.sequence += 1;
        let expected = format!("SIGNAL_LEDGER_UPDATE={}:", self.sequence);
        let deadline = Instant::now() + timeout;
        writeln!(stdin, "PREPARE_UPDATE {}", self.sequence)?;
        stdin.flush()?;
        while let Some(remaining) = deadline.checked_duration_since(Instant::now()) {
            let line = self
                .replies
                .recv_timeout(remaining)
                .map_err(io::Error::other)?;
            // A delayed READY from a timed-out request cannot authorize a retry.
            match line.strip_prefix(&expected) {
                Some("READY") if Instant::now() < deadline => return Ok(true),
                Some("BUSY") => return Ok(false),
                Some(_) => return Err(io::ErrorKind::InvalidData.into()),
                None => continue,
            }
        }
        Err(io::ErrorKind::TimedOut.into())
    }
}

impl Service {
    fn prepare_update(&self) -> io::Result<bool> {
        let mut child = self.child.lock().unwrap();
        let child = child.as_mut().ok_or(io::ErrorKind::BrokenPipe)?;
        let mut control = self.control.lock().unwrap();
        let control = control.as_mut().ok_or(io::ErrorKind::BrokenPipe)?;
        let stdin = child.stdin.as_mut().ok_or(io::ErrorKind::BrokenPipe)?;
        if !control.reserve(stdin, Duration::from_secs(4))? {
            return Ok(false);
        }
        // Commit shutdown immediately, while the Python scheduler is reserved.
        drop(child.stdin.take());
        Ok(true)
    }

    fn stop(&self) -> bool {
        if let Some(mut child) = self.child.lock().unwrap().take() {
            drop(child.stdin.take());
            let deadline = Instant::now() + Duration::from_secs(8);
            while Instant::now() < deadline {
                if let Ok(Some(status)) = child.try_wait() {
                    return status.success();
                }
                thread::sleep(Duration::from_millis(60));
            }
            let _ = child.kill();
            let _ = child.wait();
        }
        false
    }
}

fn binary(folder: &Path, name: &str) -> PathBuf {
    folder.join(format!("ledger-{name}{}", env::consts::EXE_SUFFIX))
}

fn ready_port(line: &str) -> Option<u16> {
    line.trim_end()
        .strip_prefix("SIGNAL_LEDGER_READY=")?
        .parse()
        .ok()
        .filter(|&p| p != 0)
}

fn is_dashboard(url: &Url, port: u16) -> bool {
    port != 0
        && url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port_or_known_default() == Some(port)
        && url.username().is_empty()
        && url.password().is_none()
}

fn is_startup(url: &Url) -> bool {
    #[cfg(windows)]
    return matches!(
        url.as_str(),
        "http://tauri.localhost/" | "http://tauri.localhost/index.html"
    );
    #[cfg(not(windows))]
    return url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost");
}

fn launch(service: &Service, data: &Path, smoke: bool) -> io::Result<u16> {
    let root = env::current_exe()?
        .parent()
        .ok_or_else(|| io::Error::other("No binary directory"))?
        .to_owned();
    let mut command = Command::new(binary(&root, "service"));
    command
        .args(["--desktop", "--port", "0", "--data-dir"])
        .arg(data)
        .env("SIGNAL_LEDGER_NODE", binary(&root, "node"))
        .env_remove("NODE_OPTIONS")
        .env_remove("NODE_PATH")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    if smoke {
        command.args(["--magpie-port", "1"]);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    let mut child = command.spawn()?;
    let stdout = child.stdout.take().expect("piped stdout");
    *service.child.lock().unwrap() = Some(child);
    let control = UpdateControl::new(stdout);
    let port = control
        .replies
        .recv_timeout(Duration::from_secs(100))
        .ok()
        .and_then(|line| ready_port(&line))
        .ok_or_else(|| io::Error::other("Service startup failed or timed out"))?;
    *service.control.lock().unwrap() = Some(control);
    Ok(port)
}

fn main() {
    // Smoke checks always run in a new directory, even on a developer machine.
    let smoke = env::args_os().any(|arg| arg == "--smoke-test");
    let profile = if smoke {
        Some(env::temp_dir().join(format!("ledger-check-{}", std::process::id())))
    } else {
        None
    };
    let temp = profile.clone();
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            app_update::app_update_status,
            app_update::app_update_settings,
            app_update::app_update_check,
            app_update::app_update_install,
        ])
        .manage(Service::default())
        .setup(move |app| {
            let data = if let Some(folder) = temp {
                fs::create_dir(&folder)?;
                for prefix in ["bank", "lm-bank"] {
                    fs::write(
                        folder.join(format!("{prefix}-update-status.json")),
                        r#"{"state":"current","last_checked":4102444800}"#,
                    )?;
                }
                folder
            } else {
                app.path().app_data_dir()?
            };
            let port = Arc::new(AtomicU16::new(0));
            let allowed = port.clone();
            let loaded = port.clone();
            let builder =
                WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()));
            #[cfg(windows)]
            let (frame, check) = window_frame::Frame::new(smoke);
            #[cfg(windows)]
            let loading = frame.clone();
            #[cfg(windows)]
            let builder = {
                app.add_capability(window_frame::startup_capability())?;
                let builder = builder.decorations(false);
                if smoke {
                    builder.data_directory(data.join("webview"))
                } else {
                    builder
                }
            };
            let window = builder
                .title("Signal Ledger")
                .inner_size(1280.0, 844.0)
                .min_inner_size(760.0, 540.0)
                .visible(!smoke)
                .center()
                .on_navigation(move |url| {
                    let assigned = allowed.load(Ordering::Acquire);
                    is_dashboard(url, assigned) || (assigned == 0 && is_startup(url))
                })
                .on_new_window(|_, _| NewWindowResponse::Deny)
                .on_page_load(move |window, page| {
                    let assigned = loaded.load(Ordering::Acquire);
                    #[cfg(windows)]
                    loading.page_load(window, page.event(), page.url(), assigned);
                    #[cfg(not(windows))]
                    if smoke
                        && is_dashboard(page.url(), assigned)
                        && page.event() == PageLoadEvent::Finished
                    {
                        window.app_handle().exit(0);
                    }
                })
                .build()?;
            let host = app.handle().clone();
            thread::spawn(move || {
                // Ensure even a very fast sidecar cannot skip the startup UI in smoke tests.
                #[cfg(windows)]
                if smoke && !check.startup() {
                    host.exit(3);
                    return;
                }
                let result = launch(&host.state::<Service>(), &data, smoke).and_then(|p| {
                    port.store(p, Ordering::Release);
                    let url = Url::parse(&format!("http://127.0.0.1:{p}/")).unwrap();
                    app_update::setup(&host, &data, p, smoke)?;
                    #[cfg(windows)]
                    host.add_capability(window_frame::capability(p))
                        .map_err(io::Error::other)?;
                    window.navigate(url).map_err(io::Error::other)
                });
                if result.is_err() {
                    #[cfg(windows)]
                    frame.fail(&window);
                    host.state::<Service>().stop();
                    if smoke {
                        host.exit(1);
                    } else {
                        let _ = window.eval("document.body.classList.add('failed')");
                    }
                    return;
                }
                #[cfg(windows)]
                if smoke {
                    // The hidden window must close through its real button. A missing
                    // listener or rejected close IPC must not report a passing test.
                    if check.dashboard_reload_and_close(&window) {
                        thread::sleep(Duration::from_secs(5));
                    }
                    host.exit(3);
                }
            });
            if smoke {
                let handle = app.handle().clone();
                thread::spawn(move || {
                    thread::sleep(Duration::from_secs(120));
                    handle.exit(2);
                });
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Signal Ledger initialization failed");
    app.run(move |app, event| {
        if let RunEvent::Exit = event {
            app.state::<Service>().stop();
            if let Some(folder) = &profile {
                let _ = fs::remove_dir_all(folder);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn update_control_readiness_and_retries_are_correlated() {
        let mut pipe = UpdateControl::new(
            &b"SIGNAL_LEDGER_READY=35482\r\nSIGNAL_LEDGER_UPDATE=1:READY\nSIGNAL_LEDGER_UPDATE=2:BUSY\r\nSIGNAL_LEDGER_UPDATE=3:READY\n"[..],
        );
        let wait = Duration::from_secs(1);
        assert_eq!(
            ready_port(&pipe.replies.recv_timeout(wait).unwrap()),
            Some(35482)
        );
        let mut stdin = Vec::new();
        assert!(pipe.reserve(&mut stdin, Duration::ZERO).is_err());
        // A late READY for request 1 must not override request 2's BUSY.
        assert!(!pipe.reserve(&mut stdin, wait).unwrap());
        assert!(pipe.reserve(&mut stdin, wait).unwrap());
        assert_eq!(
            stdin,
            b"PREPARE_UPDATE 1\nPREPARE_UPDATE 2\nPREPARE_UPDATE 3\n"
        );
    }

    #[test]
    fn no_shutdown_for_malformed_or_incomplete_update_replies() {
        for bad in [
            "",
            "SIGNAL_LEDGER_UPDATE=1:READY",
            "SIGNAL_LEDGER_UPDATE=1:READY!\n",
            "SIGNAL_LEDGER_UPDATE=15:READY\n",
            "SIGNAL_LEDGER_UPDATE=1:BUSY\n",
        ] {
            let mut pipe = UpdateControl::new(bad.as_bytes());
            assert!(!matches!(
                pipe.reserve(&mut Vec::new(), Duration::from_secs(1)),
                Ok(true)
            ));
        }
    }

    #[test]
    fn only_child_loopback_origin_is_accepted() {
        assert_eq!(ready_port("SIGNAL_LEDGER_READY=35482\r\n"), Some(35482));
        for line in [
            "SIGNAL_LEDGER_READY=0",
            "SIGNAL_LEDGER_READY=70000",
            "SIGNAL_LEDGER_READY=https://example.com",
        ] {
            assert_eq!(ready_port(line), None);
        }
        assert!(is_dashboard(
            &Url::parse("http://127.0.0.1:35482/").unwrap(),
            35482
        ));
        for input in [
            "http://127.0.0.1:35483/",
            "https://example.com:35482/",
            "http://127.0.0.1:35482@example.com/",
        ] {
            assert!(!is_dashboard(&Url::parse(input).unwrap(), 35482));
        }
    }
}
