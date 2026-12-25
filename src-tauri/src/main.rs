#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    env, fs,
    io::{self, BufRead, BufReader, Read},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicU16, Ordering},
        mpsc, Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{
    webview::{NewWindowResponse, PageLoadEvent},
    Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder,
};

// Only the process started by this window belongs to us. Closing stdin also
// releases the Python server if the host exits before the normal shutdown path.
#[derive(Default)]
struct Service(Mutex<Option<Child>>);

impl Service {
    fn stop(&self) {
        if let Some(mut child) = self.0.lock().unwrap().take() {
            drop(child.stdin.take());
            let deadline = Instant::now() + Duration::from_secs(8);
            while Instant::now() < deadline {
                if let Ok(Some(_)) = child.try_wait() {
                    return;
                }
                thread::sleep(Duration::from_millis(60));
            }
            let _ = child.kill();
            let _ = child.wait();
        }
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
    *service.0.lock().unwrap() = Some(child);
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let _ = BufReader::new(stdout.take(128)).read_line(&mut line);
        let _ = tx.send(ready_port(&line));
    });
    rx.recv_timeout(Duration::from_secs(100))
        .ok()
        .flatten()
        .ok_or_else(|| io::Error::other("Service startup failed or timed out"))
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
            let window =
                WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                    .title("Signal Ledger")
                    .inner_size(1280.0, 844.0)
                    .min_inner_size(760.0, 540.0)
                    .visible(!smoke)
                    .center()
                    .on_navigation(move |url| {
                        let assigned = allowed.load(Ordering::Acquire);
                        is_dashboard(url, assigned)
                            || (assigned == 0
                                && (url.scheme() == "tauri"
                                    || url.host_str() == Some("tauri.localhost")))
                    })
                    .on_new_window(|_, _| NewWindowResponse::Deny)
                    .on_page_load(move |window, page| {
                        if smoke
                            && page.event() == PageLoadEvent::Finished
                            && is_dashboard(page.url(), loaded.load(Ordering::Acquire))
                        {
                            window.app_handle().exit(0);
                        }
                    })
                    .build()?;
            let host = app.handle().clone();
            thread::spawn(move || {
                let result = launch(&host.state::<Service>(), &data, smoke).and_then(|p| {
                    port.store(p, Ordering::Release);
                    let url = Url::parse(&format!("http://127.0.0.1:{p}/")).unwrap();
                    window.navigate(url).map_err(io::Error::other)
                });
                if result.is_err() {
                    host.state::<Service>().stop();
                    if smoke {
                        host.exit(1);
                    } else {
                        let _ = window.eval("document.body.classList.add('failed')");
                    }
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
