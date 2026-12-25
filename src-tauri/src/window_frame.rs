use std::{
    thread,
    time::{Duration, Instant},
};
use tauri::{ipc::CapabilityBuilder, Manager, WebviewWindow};

// Only the app's own ephemeral dashboard port gets these window actions. Do not
// enable global Tauri APIs or authorize a wildcard localhost/remote origin.
pub fn capability(port: u16) -> CapabilityBuilder {
    CapabilityBuilder::new("dashboard-frame")
        .local(false)
        .webview("main")
        .remote(format!("http://127.0.0.1:{port}/"))
        .permission("core:window:allow-is-maximized")
        .permission("core:window:allow-set-decorations")
        .permission("core:window:allow-start-dragging")
        .permission("core:window:allow-internal-toggle-maximize")
        .permission("core:window:allow-minimize")
        .permission("core:window:allow-close")
}

pub fn mount(window: WebviewWindow, smoke: bool) {
    // The splash screen retains its native caption, as does the dashboard if
    // its UI or IPC is unavailable. The script hides it as the last step.
    if window.eval(include_str!("window-frame.js")).is_err() {
        if smoke {
            window.app_handle().exit(3);
        }
        return;
    }
    if smoke {
        // A successful page load alone cannot prove that the custom controls
        // can actually communicate with the native window under our CSP.
        thread::spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(10);
            while Instant::now() < deadline {
                if matches!(window.is_decorated(), Ok(false)) {
                    window.app_handle().exit(0);
                    return;
                }
                thread::sleep(Duration::from_millis(50));
            }
            window.app_handle().exit(3);
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tauri::{
        ipc::RuntimeCapability,
        utils::{acl::capability::CapabilityFile, url::UrlPattern},
        Url,
    };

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
            "http://127.0.0.1:35692/",
            "http://localhost:35691/",
            "https://127.0.0.1:35691/",
            "http://example.com:35691/",
        ] {
            assert!(!origin.test(&Url::parse(other).unwrap()), "{other}");
        }
    }
}
