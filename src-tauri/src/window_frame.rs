use std::{
    sync::{mpsc, Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use tauri::{ipc::CapabilityBuilder, webview::PageLoadEvent, Url, WebviewWindow};

fn window_actions(capability: CapabilityBuilder) -> CapabilityBuilder {
    capability
        .webview("main")
        .permission("core:window:allow-is-maximized")
        .permission("core:window:allow-set-decorations")
        .permission("core:window:allow-start-dragging")
        .permission("core:window:allow-internal-toggle-maximize")
        .permission("core:window:allow-minimize")
        .permission("core:window:allow-close")
}

pub fn startup_capability() -> CapabilityBuilder {
    window_actions(CapabilityBuilder::new("startup-frame").local(true))
}

// Never grant IPC to a wildcard localhost origin: only this child server's root.
pub fn capability(port: u16) -> CapabilityBuilder {
    window_actions(
        CapabilityBuilder::new("dashboard-frame")
            .local(false)
            // Tauri treats a bare slash as any path. An empty URLPattern group
            // after the slash keeps it literal and excludes e.g. /api/state.
            .remote(format!("http://127.0.0.1:{port}/{{}}")),
    )
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Screen {
    Startup,
    Dashboard,
}

fn screen(url: &Url, port: u16) -> Option<Screen> {
    if crate::is_startup(url) {
        Some(Screen::Startup)
    } else if crate::is_dashboard(url, port) && url.path() == "/" {
        Some(Screen::Dashboard)
    } else {
        None
    }
}

// Each load owns a single completion channel. Replacing it cancels an unfinished
// load, and the revision also invalidates any already dispatched JS callbacks.
#[derive(Default)]
struct Navigation {
    revision: u64,
    pending: Option<(Url, mpsc::Sender<()>)>,
    stopped: bool,
}

impl Navigation {
    fn begin(&mut self, url: &Url) -> (u64, mpsc::Receiver<()>) {
        self.revision += 1;
        let (tx, rx) = mpsc::channel();
        self.pending = Some((url.clone(), tx));
        (self.revision, rx)
    }

    fn finish(&mut self, url: &Url) {
        // A delayed completion from the splash must not consume the dashboard's
        // completion channel. A mismatched load with no valid finish times out.
        if let Some((_, tx)) = self.pending.take_if(|(expected, _)| expected == url) {
            let _ = tx.send(());
        }
    }

    fn current(&self, revision: u64) -> bool {
        !self.stopped && self.revision == revision
    }
}

pub struct Frame {
    navigation: Mutex<Navigation>,
    report: Option<mpsc::Sender<Option<Screen>>>,
}

pub struct SmokeCheck(mpsc::Receiver<Option<Screen>>);

impl SmokeCheck {
    fn verified(&self, screen: Screen) -> bool {
        self.0.recv_timeout(Duration::from_secs(16)) == Ok(Some(screen))
    }

    pub fn startup(&self) -> bool {
        self.verified(Screen::Startup)
    }

    pub fn dashboard_reload_and_close(&self, window: &WebviewWindow) -> bool {
        self.verified(Screen::Dashboard)
            && window.reload().is_ok()
            && self.verified(Screen::Dashboard)
            && window.eval("document.querySelector('#window-controls > button[data-window-action=close]').click()").is_ok()
    }
}

impl Frame {
    pub fn new(smoke: bool) -> (Arc<Self>, SmokeCheck) {
        let (tx, rx) = mpsc::channel();
        (
            Arc::new(Self {
                navigation: Mutex::default(),
                report: smoke.then_some(tx),
            }),
            SmokeCheck(rx),
        )
    }

    pub fn page_load(
        self: &Arc<Self>,
        window: WebviewWindow,
        event: PageLoadEvent,
        url: &Url,
        port: u16,
    ) {
        let mut navigation = self.navigation.lock().unwrap();
        if navigation.stopped {
            return;
        }
        if event == PageLoadEvent::Finished {
            navigation.finish(url);
            return;
        }
        // Keep the frame borderless throughout normal startup, navigation and
        // reload. A missing Finished event must still leave a way to close it.
        let (revision, rx) = navigation.begin(url);
        let frame = self.clone();
        let requested = url.clone();
        thread::spawn(move || {
            let loaded = rx.recv_timeout(Duration::from_secs(10)).ok();
            if !frame.current(revision) {
                return;
            }
            let ready = loaded
                .and_then(|()| screen(&requested, port))
                .filter(|_| frame.mount(&window, revision, &requested));
            // Serialize the final decision with the next WebView2 navigation.
            let host = window.clone();
            let _ = window.run_on_main_thread(move || {
                if !frame.current(revision) {
                    return;
                }
                let verified = ready.filter(|_| match host.is_decorated() {
                    Ok(false) => true,
                    // Only a previous failed load can leave a native caption.
                    Ok(true) if frame.report.is_none() => host.set_decorations(false).is_ok(),
                    _ => false,
                });
                if verified.is_none() {
                    restore(&host, revision);
                }
                if let Some(report) = &frame.report {
                    let _ = report.send(verified);
                }
            });
        });
    }

    fn current(&self, revision: u64) -> bool {
        self.navigation.lock().unwrap().current(revision)
    }

    fn mount(&self, window: &WebviewWindow, revision: u64, url: &Url) -> bool {
        let deadline = Instant::now() + Duration::from_secs(4);
        let install = format!(
            "{}({revision}, {})",
            include_str!("window-frame.js"),
            serde_json::json!(url.as_str())
        );
        let poll = format!("window.__ledgerFrame?.status({revision})");
        let mut script = install.as_str();
        // ExecuteScript serializes the return value immediately, NOT an awaited
        // promise. Poll a synchronous DOM check until native IPC has resolved.
        while self.current(revision) && Instant::now() < deadline {
            let (tx, rx) = mpsc::channel();
            if window
                .eval_with_callback(script, move |value| {
                    let _ = tx.send(value);
                })
                .is_err()
            {
                return false;
            }
            match rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .as_deref()
            {
                Ok("true") => return true,
                Ok("0") => {
                    script = &poll;
                    thread::sleep(Duration::from_millis(35));
                }
                _ => return false,
            }
        }
        false
    }

    pub fn fail(&self, window: &WebviewWindow) {
        let revision = {
            let mut navigation = self.navigation.lock().unwrap();
            navigation.stopped = true;
            navigation.pending.take();
            navigation.revision
        };
        restore(window, revision);
    }
}

fn restore(window: &WebviewWindow, revision: u64) {
    // This path also works if injected JS or Tauri's IPC is entirely unavailable.
    if window.set_decorations(true).is_ok() {
        let _ = window.eval(format!("window.__ledgerFrame?.dispose({revision})"));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tauri::{
        ipc::RuntimeCapability,
        utils::{acl::capability::CapabilityFile, url::UrlPattern},
    };

    #[test]
    fn startup_has_only_local_main_window_actions() {
        let CapabilityFile::Capability(startup) = startup_capability().build() else {
            panic!("expected local capability");
        };
        let CapabilityFile::Capability(remote) = capability(35691).build() else {
            panic!("expected remote capability");
        };
        assert!(startup.local && startup.windows.is_empty() && startup.remote.is_none());
        assert_eq!(startup.webviews, ["main"]);
        assert_eq!(startup.permissions, remote.permissions);
        assert_eq!(startup.permissions.len(), 6);
    }

    #[test]
    fn injects_only_into_known_documents() {
        for input in [
            "http://tauri.localhost/",
            "http://tauri.localhost/index.html",
        ] {
            assert_eq!(
                screen(&Url::parse(input).unwrap(), 0),
                Some(Screen::Startup)
            );
        }
        assert_eq!(
            screen(&Url::parse("http://127.0.0.1:35691/").unwrap(), 35691),
            Some(Screen::Dashboard)
        );
        for input in [
            "http://tauri.localhost:35482/",
            "http://example.org@tauri.localhost/",
            "http://tauri.localhost/other.html",
            "http://tauri.localhost.example.com/",
            "http://127.0.0.1:35691/api/state",
            "http://127.0.0.1:35692/",
            "about:blank",
        ] {
            assert_eq!(screen(&Url::parse(input).unwrap(), 35691), None, "{input}");
        }
    }

    #[test]
    fn old_load_callbacks_cannot_override_newer_windows_or_failed_startup() {
        let mut navigation = Navigation::default();
        let startup = Url::parse("http://tauri.localhost/").unwrap();
        let target = Url::parse("http://127.0.0.1:35691/").unwrap();
        let (splash, pending) = navigation.begin(&startup);
        let (dashboard, loaded) = navigation.begin(&target);
        assert!(pending.recv().is_err());
        navigation.finish(&startup);
        assert_eq!(loaded.try_recv(), Err(mpsc::TryRecvError::Empty));
        navigation.finish(&target);
        assert_eq!(loaded.try_recv(), Ok(()));
        assert!(!navigation.current(splash));
        assert!(navigation.current(dashboard));
        let (refresh, _loaded) = navigation.begin(&target);
        assert!(!navigation.current(dashboard));
        assert!(navigation.current(refresh));
        navigation.stopped = true;
        assert!(!navigation.current(refresh));
    }

    #[test]
    fn window_actions_are_scoped_to_the_assigned_dashboard() {
        let CapabilityFile::Capability(cap) = capability(35691).build() else {
            panic!("expected one capability");
        };
        assert!(!cap.local && cap.windows.is_empty());
        assert_eq!(cap.webviews, ["main"]);
        let urls = cap.remote.unwrap().urls;
        assert_eq!(urls.len(), 1);
        let origin: UrlPattern = urls[0].parse().unwrap();
        assert!(origin.test(&Url::parse("http://127.0.0.1:35691/").unwrap()));
        for other in [
            "http://tauri.localhost/",
            "http://127.0.0.1:35691/other",
            "http://127.0.0.1:35692/",
            "http://localhost:35691/",
            "https://127.0.0.1:35691/",
            "http://example.com:35691/",
        ] {
            assert!(!origin.test(&Url::parse(other).unwrap()), "{other}");
        }
    }
}
