//! Narrow desktop IPC: app_update_status(), app_update_settings({auto, source}),
//! app_update_check(), app_update_install({version}). All return Status; poll
//! while checking, downloading or installing. Only the Rust side chooses URLs.
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::Mutex,
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tauri::{ipc::CapabilityBuilder, AppHandle, Manager, Url, WebviewWindow};
use tauri_plugin_updater::{Update, UpdaterExt};

const DAY: u64 = 24 * 60 * 60;
const MANIFEST_LIMIT: usize = 128 * 1024;
const INVALID: &str = "版本清单或平台安装包信息无效，请切换更新源后重试。";
const NETWORK: &str = "无法连接更新源，请稍后重试或切换更新源。";
const SAVE: &str = "无法写入应用更新设置，请检查数据目录权限。";
const PORTABLE: &str = "当前为便携版，请从 Release 下载对应平台的新版本。";
const BUSY: &str = "正在处理更新，请稍候。";
type Result<T> = std::result::Result<T, &'static str>;

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    #[default]
    Auto,
    Github,
    Gitee,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum Phase {
    Idle,
    Checking,
    Current,
    Available,
    Downloading,
    Installing,
    Error,
}

#[derive(Serialize)]
pub struct Status {
    version: String,
    auto: bool,
    source: Source,
    state: Phase,
    last_checked: Option<u64>, // Unix seconds
    latest: Option<String>,    // X.Y.Z without a v prefix
    notes: Option<String>,
    resolved_source: Option<Source>,
    message: String,
    can_install: bool,
    progress: Option<u8>, // 0..=100 when the total size is known
}

impl Source {
    fn order(self) -> &'static [Source] {
        match self {
            Self::Auto => &[Self::Github, Self::Gitee],
            Self::Github => &[Self::Github],
            Self::Gitee => &[Self::Gitee],
        }
    }

    fn endpoint(self) -> Result<&'static str> {
        match self {
            Self::Github => Ok("https://raw.githubusercontent.com/stickerwu/signal-ledger/main/updates/github.json"),
            Self::Gitee => Ok("https://gitee.com/stickerwu/signal-ledger/raw/main/updates/gitee.json"),
            Self::Auto => Err(INVALID),
        }
    }

    fn package_url(self, version: &str, target: &str) -> Result<String> {
        let domain = match self {
            Self::Github => "github.com",
            Self::Gitee => "gitee.com",
            Self::Auto => return Err(INVALID),
        };
        let file = match target {
            "windows-x86_64" => "windows-x64-setup.exe",
            "darwin-x86_64" => "macos-x64.app.tar.gz",
            "darwin-aarch64" => "macos-arm64.app.tar.gz",
            "linux-x86_64" => "linux-amd64.deb",
            "linux-aarch64" => "linux-arm64.deb",
            _ => return Err("当前平台不支持应用内更新。"),
        };
        Ok(format!("https://{domain}/stickerwu/signal-ledger/releases/download/v{version}/Signal-Ledger-{version}-{file}"))
    }

    fn accepts_cdn(self, url: &Url) -> bool {
        url.scheme() == "https"
            && url.port().is_none()
            && url.username().is_empty()
            && url.password().is_none()
            && matches!(
                (self, url.host_str()),
                (Self::Github, Some("release-assets.githubusercontent.com"))
                    | (Self::Gitee, Some("foruda.gitee.com"))
            )
    }
}

// The portable Linux archive contains binaries extracted from the DEB, so its
// embedded Tauri bundle marker alone cannot distinguish it from an installation.
fn installable() -> bool {
    #[cfg(target_os = "linux")]
    return tauri::utils::platform::bundle_type() == Some(tauri::utils::config::BundleType::Deb)
        && std::env::current_exe().is_ok_and(|p| p == Path::new("/usr/bin/signal-ledger"));
    #[cfg(target_os = "macos")]
    return std::env::current_exe().is_ok_and(|p| {
        p.ancestors()
            .nth(3)
            .and_then(|app| app.extension())
            .is_some_and(|e| e == "app")
            && p.parent().is_some_and(|d| d.ends_with("Contents/MacOS"))
    });
    #[cfg(windows)]
    return true;
}

fn stable_version(value: &str) -> bool {
    let mut parts = value.split('.');
    (0..3).all(|_| {
        parts
            .next()
            .is_some_and(|s| s.parse::<u16>().is_ok_and(|part| part.to_string() == s))
    }) && parts.next().is_none()
}

// Treat both network and cached JSON as untrusted. restore_update enforces
// signed-version binding even when a cached manifest has been modified.
fn restore<R: tauri::Runtime>(
    app: &AppHandle<R>,
    source: Source,
    manifest: &Value,
) -> Result<Option<Update>> {
    let version = manifest["version"]
        .as_str()
        .filter(|s| stable_version(s))
        .ok_or(INVALID)?;
    let target = tauri_plugin_updater::target().ok_or(INVALID)?;
    if !manifest["platforms"].is_object() {
        return Err(INVALID);
    }
    let updater = app
        .updater_builder()
        .target(&target)
        .version_comparator(|current, release| release.version > current)
        .endpoints(vec![Url::parse(source.endpoint()?).map_err(|_| INVALID)?])
        .and_then(|builder| builder.build())
        .map_err(|_| INVALID)?;
    let update = updater
        .restore_update(manifest.clone())
        .map_err(|_| INVALID)?;
    if let Some(item) = &update {
        let expected = source.package_url(version, &target)?;
        if item.version != version
            || item.signature.trim().is_empty()
            || item.download_url.as_str() != expected
            || manifest["platforms"][&target]["url"].as_str() != Some(expected.as_str())
        {
            return Err(INVALID);
        }
    }
    Ok(update)
}

fn gitee_attachment(url: &Url, filename: &str) -> bool {
    url.as_str()
        .strip_prefix("https://gitee.com/stickerwu/signal-ledger/attach_files/")
        .and_then(|p| p.split_once("/download"))
        .is_some_and(|(id, tail)| {
            !id.is_empty()
                && id.bytes().all(|c| c.is_ascii_digit())
                && (tail.is_empty() || tail.strip_prefix('/') == Some(filename))
        })
}

fn accepts_redirect(asset: Option<Source>, previous: &[Url], next: &Url) -> bool {
    let [origin, hops @ ..] = previous else {
        return false;
    };
    let Some(source) = asset else {
        // The manifest may move to the raw host, never another repository or branch.
        const RAW: &str =
            "https://raw.giteeusercontent.com/stickerwu/signal-ledger/raw/main/updates/gitee.json";
        // Gitee may add one short-lived signature. Keep the request URL intact;
        // never send this query to another host, repository or manifest.
        let Some(suffix) = next.as_str().strip_prefix(RAW) else {
            return false;
        };
        let signed = suffix.starts_with("?signature=")
            && suffix.len() <= 4096
            && !suffix.contains(['&', '#'])
            && next.query_pairs().next().is_some_and(|(_, value)| {
                !value.is_empty()
                    && value.bytes().all(|b| {
                        b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'=')
                    })
            });
        return hops.is_empty()
            && Source::Gitee.endpoint() == Ok(origin.as_str())
            && (suffix.is_empty() || signed);
    };
    // restore() has already pinned the exact initial Release asset, including
    // version and architecture. Keep that source throughout the redirect chain.
    let Some((version, filename)) = origin
        .path()
        .strip_prefix("/stickerwu/signal-ledger/releases/download/v")
        .and_then(|path| path.split_once('/'))
    else {
        return false;
    };
    let Some(target) = tauri_plugin_updater::target() else {
        return false;
    };
    if !stable_version(version)
        || source.package_url(version, &target).as_deref() != Ok(origin.as_str())
    {
        return false;
    }
    match hops {
        [] => {
            source.accepts_cdn(next)
                || (source == Source::Gitee && gitee_attachment(next, filename))
        }
        [via] => {
            source == Source::Gitee && gitee_attachment(via, filename) && source.accepts_cdn(next)
        }
        _ => false,
    }
}

// Limit streamed bytes even when the server omits Content-Length.
async fn fetch(url: &str, asset: Option<Source>, mut progress: impl FnMut(u8)) -> Result<Vec<u8>> {
    let limit = if asset.is_some() {
        256 * 1024 * 1024
    } else {
        MANIFEST_LIMIT
    };
    let mut response = reqwest::Client::builder()
        .https_only(true)
        .connect_timeout(Duration::from_secs(8))
        .timeout(Duration::from_secs(if asset.is_some() { 300 } else { 15 }))
        .user_agent(concat!("Signal-Ledger/", env!("CARGO_PKG_VERSION")))
        .redirect(reqwest::redirect::Policy::custom(move |attempt| {
            if accepts_redirect(asset, attempt.previous(), attempt.url()) {
                attempt.follow()
            } else {
                attempt.stop()
            }
        }))
        .build()
        .map_err(|_| NETWORK)?
        .get(url)
        .send()
        .await
        .map_err(|_| NETWORK)?;
    if response.status() != reqwest::StatusCode::OK {
        return Err(NETWORK);
    }
    let total = response.content_length().filter(|n| *n > 0);
    if total.is_some_and(|n| n > limit as u64) {
        return Err(INVALID);
    }
    let mut bytes = Vec::new();
    let mut percent = 0;
    while let Some(chunk) = response.chunk().await.map_err(|_| NETWORK)? {
        if chunk.len() > limit - bytes.len() {
            return Err(INVALID);
        }
        bytes.extend_from_slice(&chunk);
        if let Some(n) = total {
            let next = (bytes.len() as u64 * 100 / n).min(100) as u8;
            if next != percent {
                percent = next;
                progress(next);
            }
        }
    }
    Ok(bytes)
}

async fn check_source(app: &AppHandle, source: Source) -> Result<Option<Update>> {
    let raw = fetch(source.endpoint()?, None, |_| {}).await?;
    restore(
        app,
        source,
        &serde_json::from_slice(&raw).map_err(|_| INVALID)?,
    )
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[derive(Clone, Serialize, Deserialize)]
struct Preferences {
    auto: bool,
    source: Source,
    last_checked: Option<u64>,
    resolved_source: Option<Source>,
    pending: Option<Value>,
    #[serde(default)]
    install_failed: bool,
}

impl Preferences {
    fn new(auto: bool, source: Source) -> Self {
        Self {
            auto,
            source,
            last_checked: None,
            resolved_source: None,
            pending: None,
            install_failed: false,
        }
    }

    fn load(path: &Path) -> io::Result<Self> {
        match fs::read(path) {
            Ok(bytes) if bytes.len() <= MANIFEST_LIMIT * 2 => Ok(serde_json::from_slice(&bytes)?),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Self::new(true, Source::Auto)),
            Err(e) => Err(e),
            _ => Err(io::ErrorKind::InvalidData.into()),
        }
    }

    fn save(&self, path: &Path) -> Result<()> {
        let mut file =
            tempfile::NamedTempFile::new_in(path.parent().ok_or(SAVE)?).map_err(|_| SAVE)?;
        serde_json::to_writer(&mut file, self).map_err(|_| SAVE)?;
        file.as_file().sync_all().map_err(|_| SAVE)?;
        file.persist(path).map_err(|_| SAVE)?;
        Ok(())
    }

    fn due(&self, time: u64) -> bool {
        self.auto
            && self
                .last_checked
                .is_none_or(|checked| checked > time || time - checked >= DAY)
    }
}

struct Session {
    prefs: Preferences,
    phase: Phase,
    error: Option<&'static str>,
    progress: Option<u8>,
}

impl Session {
    fn new(prefs: Preferences) -> Self {
        let phase = if prefs.install_failed
            || (prefs.last_checked.is_some() && prefs.resolved_source.is_none())
        {
            Phase::Error
        } else if prefs.pending.is_some() {
            Phase::Available
        } else if prefs.last_checked.is_some() {
            Phase::Current
        } else {
            Phase::Idle
        };
        Self {
            prefs,
            phase,
            error: None,
            progress: None,
        }
    }

    fn busy(&self) -> bool {
        matches!(
            self.phase,
            Phase::Checking | Phase::Downloading | Phase::Installing
        )
    }

    fn fail(&mut self, error: &'static str) {
        self.phase = Phase::Error;
        self.error = Some(error);
        self.progress = None;
    }

    fn status(&self) -> Status {
        let latest = self
            .prefs
            .pending
            .as_ref()
            .and_then(|p| p["version"].as_str())
            .map(str::to_owned);
        let notes = self
            .prefs
            .pending
            .as_ref()
            .and_then(|p| p["notes"].as_str())
            .map(|s| s.chars().take(1500).collect());
        let can_install = self.phase == Phase::Available && installable();
        let message = match self.phase {
            Phase::Idle => "尚未检查应用更新。",
            Phase::Checking => "正在检查应用更新…",
            Phase::Current => "已是最新版本。",
            Phase::Available if !can_install => PORTABLE,
            Phase::Available => "发现新版本，确认后下载并验证签名。",
            Phase::Downloading => "正在下载并验证安装包…",
            Phase::Installing => "正在安装，完成后将自动重启。",
            Phase::Error if self.prefs.install_failed => "上次安装未完成，请重新检查更新。",
            Phase::Error => self.error.unwrap_or(NETWORK),
        };
        Status {
            version: env!("CARGO_PKG_VERSION").to_owned(),
            auto: self.prefs.auto,
            source: self.prefs.source,
            state: self.phase,
            last_checked: self.prefs.last_checked,
            latest,
            notes,
            resolved_source: self.prefs.resolved_source,
            message: message.to_owned(),
            can_install,
            progress: self.progress,
        }
    }
}

struct Updates {
    path: PathBuf,
    port: u16,
    smoke: bool,
    session: Mutex<Session>,
}

fn capability(port: u16) -> CapabilityBuilder {
    CapabilityBuilder::new("dashboard-app-update")
        .local(false)
        .webview("main")
        .remote(format!("http://127.0.0.1:{port}/"))
        .permission("allow-dashboard-updates")
}

fn trusted(label: &str, url: &Url, port: u16) -> bool {
    label == "main" && url.path() == "/" && crate::is_dashboard(url, port)
}

fn authorized(window: &WebviewWindow) -> Result<tauri::State<'_, Updates>> {
    let state = window.state::<Updates>();
    if window
        .url()
        .is_ok_and(|url| trusted(window.label(), &url, state.port))
    {
        Ok(state)
    } else {
        Err("仅限当前桌面主窗口操作。")
    }
}

pub fn setup(app: &AppHandle, data: &Path, port: u16, smoke: bool) -> io::Result<()> {
    let path = data.join("app-updates.json");
    let mut session = match Preferences::load(&path) {
        Ok(mut prefs) => {
            if let Some(manifest) = &prefs.pending {
                let offer = prefs
                    .resolved_source
                    .filter(|s| prefs.source.order().contains(s))
                    .ok_or(INVALID)
                    .and_then(|s| restore(app, s, manifest));
                match offer {
                    Ok(None) => {
                        prefs.pending = None;
                        prefs.install_failed = false;
                    }
                    Err(_) => {
                        prefs = Preferences::new(prefs.auto, prefs.source);
                    }
                    Ok(Some(_)) => (),
                }
            }
            Session::new(prefs)
        }
        Err(_) => {
            // Do not silently opt the user back into network checks on read failure.
            let mut session = Session::new(Preferences::new(false, Source::Auto));
            session.fail("读取更新设置失败，自动检查已暂停，请重新保存设置。");
            session
        }
    };
    if smoke {
        session.prefs.auto = false;
    }
    app.manage(Updates {
        path,
        port,
        smoke,
        session: Mutex::new(session),
    });
    app.add_capability(capability(port))
        .map_err(io::Error::other)?;
    if !smoke {
        let handle = app.clone();
        thread::spawn(move || loop {
            start_check(&handle, true);
            thread::sleep(Duration::from_secs(60));
        });
    }
    Ok(())
}

#[tauri::command]
pub fn app_update_status(window: WebviewWindow) -> Result<Status> {
    Ok(authorized(&window)?.session.lock().unwrap().status())
}

#[tauri::command]
pub fn app_update_settings(window: WebviewWindow, auto: bool, source: Source) -> Result<Status> {
    let updates = authorized(&window)?;
    let mut session = updates.session.lock().unwrap();
    if updates.smoke || session.busy() {
        return Err(BUSY);
    }
    let mut prefs = if source != session.prefs.source {
        Preferences::new(auto, source)
    } else {
        session.prefs.clone()
    };
    prefs.auto = auto;
    prefs.save(&updates.path)?;
    *session = Session::new(prefs);
    Ok(session.status())
}

#[tauri::command]
pub fn app_update_check(window: WebviewWindow) -> Result<Status> {
    authorized(&window)?;
    Ok(start_check(window.app_handle(), false))
}

fn start_check(app: &AppHandle, automatic: bool) -> Status {
    let updates = app.state::<Updates>();
    let mut session = updates.session.lock().unwrap();
    if updates.smoke || session.busy() || (automatic && !session.prefs.due(now())) {
        return session.status();
    }
    let source = session.prefs.source;
    session.phase = Phase::Checking;
    session.progress = None;
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut result = Err(NETWORK);
        for &chosen in source.order() {
            result = check_source(&handle, chosen)
                .await
                .map(|update| (chosen, update));
            if result.is_ok() {
                break;
            }
        }
        let updates = handle.state::<Updates>();
        let mut session = updates.session.lock().unwrap();
        session.prefs.last_checked = Some(now());
        session.prefs.install_failed = false;
        match result {
            Ok((chosen, update)) => {
                session.prefs.resolved_source = Some(chosen);
                session.prefs.pending = update.map(|item| item.raw_json);
                session.phase = if session.prefs.pending.is_some() {
                    Phase::Available
                } else {
                    Phase::Current
                };
            }
            Err(error) => {
                session.prefs.pending = None;
                session.prefs.resolved_source = None;
                session.fail(error);
            }
        }
        if let Err(error) = session.prefs.save(&updates.path) {
            session.fail(error);
        }
    });
    session.status()
}

async fn download(app: &AppHandle, source: Source, update: &Update) -> Result<Vec<u8>> {
    let updates = app.state::<Updates>();
    let bytes = fetch(update.download_url.as_str(), Some(source), |p| {
        updates.session.lock().unwrap().progress = Some(p);
    })
    .await?;
    // Verify before even touching the running service. install() verifies again.
    update
        .verify(&bytes)
        .map_err(|_| "安装包签名或版本校验失败，已取消安装。")?;
    Ok(bytes)
}

async fn download_release(app: &AppHandle, preferences: Preferences) -> Result<(Update, Vec<u8>)> {
    let chosen = preferences.resolved_source.ok_or(INVALID)?;
    let manifest = preferences.pending.ok_or(INVALID)?;
    let update = restore(app, chosen, &manifest)?.ok_or(INVALID)?;
    match download(app, chosen, &update).await {
        Ok(bytes) => Ok((update, bytes)),
        Err(NETWORK) if preferences.source == Source::Auto => {
            // A mirror must offer exactly the version the user confirmed.
            let other = if chosen == Source::Github {
                Source::Gitee
            } else {
                Source::Github
            };
            let mirror = check_source(app, other)
                .await?
                .filter(|m| m.version == update.version)
                .ok_or("备用源版本不同，请稍后重新检查更新。")?;
            let updates = app.state::<Updates>();
            {
                let mut session = updates.session.lock().unwrap();
                session.prefs.resolved_source = Some(other);
                session.prefs.pending = Some(mirror.raw_json.clone());
                session.progress = None;
            }
            let bytes = download(app, other, &mirror).await?;
            Ok((mirror, bytes))
        }
        Err(error) => Err(error),
    }
}

fn prepare_install(app: &AppHandle) -> Result<()> {
    let window = app
        .get_webview_window("main")
        .ok_or("主窗口已关闭，已取消安装。")?;
    authorized(&window)?;
    // Only the sidecar can atomically check ongoing/queued probes and exclude
    // new ones. A webview snapshot can be stale by the time the package arrives.
    match app.state::<crate::Service>().prepare_update() {
        Ok(true) => Ok(()),
        Ok(false) => Err("正在检测或排队，已取消安装，请在检测结束后重试。"),
        Err(_) => Err("无法确认本机服务空闲，已取消安装，请稍后重试。"),
    }
}

#[tauri::command]
pub fn app_update_install(window: WebviewWindow, version: String) -> Result<Status> {
    let updates = authorized(&window)?;
    let mut session = updates.session.lock().unwrap();
    if updates.smoke
        || session.phase != Phase::Available
        || session.status().latest.as_deref() != Some(&version)
    {
        return Err("可用版本已变化，请重新检查更新。");
    }
    if !installable() {
        return Err(PORTABLE);
    }
    session.phase = Phase::Downloading;
    session.progress = None;
    let preferences = session.prefs.clone();
    let app = window.app_handle().clone();
    tauri::async_runtime::spawn(async move {
        let updates = app.state::<Updates>();
        let (update, bytes) = match download_release(&app, preferences).await {
            Ok(verified) => verified,
            Err(error) => {
                updates.session.lock().unwrap().fail(error);
                return;
            }
        };
        tauri::async_runtime::spawn_blocking(move || {
            {
                let updates = app.state::<Updates>();
                let prepared = prepare_install(&app);
                let mut session = updates.session.lock().unwrap();
                if let Err(error) = prepared {
                    session.fail(error);
                    return;
                }
                session.phase = Phase::Installing;
                session.progress = Some(100);
            }
            // Windows NSIS exits and relaunches itself on success. If an installer
            // fails or is cancelled after shutdown, restart the original host so
            // the dashboard is never left connected to a stopped sidecar.
            if !app.state::<crate::Service>().stop() || update.install(bytes).is_err() {
                let updates = app.state::<Updates>();
                let mut session = updates.session.lock().unwrap();
                session.prefs.install_failed = true;
                if session.prefs.save(&updates.path).is_err() {
                    eprintln!("Signal Ledger: could not save application update status");
                }
            }
            app.request_restart();
        });
    });
    Ok(session.status())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tauri::{
        ipc::RuntimeCapability,
        test::{mock_builder, mock_context, noop_assets},
        utils::acl::capability::CapabilityFile,
    };

    #[test]
    fn dashboard_scope_never_grants_general_updater_access() {
        let CapabilityFile::Capability(cap) = capability(36271).build() else {
            panic!()
        };
        assert!(!cap.local && cap.windows.is_empty());
        assert_eq!(cap.webviews, ["main"]);
        assert_eq!(cap.remote.unwrap().urls, ["http://127.0.0.1:36271/"]);
        assert_eq!(
            serde_json::to_value(cap.permissions).unwrap(),
            json!(["allow-dashboard-updates"])
        );
        let good = Url::parse("http://127.0.0.1:36271/").unwrap();
        assert!(trusted("main", &good, 36271));
        assert!(!trusted("other", &good, 36271));
        assert!(!trusted("main", &good, 36272));
        assert!(!trusted("main", &good.join("api/state").unwrap(), 36271));
    }

    #[test]
    fn daily_timer_and_opt_out_survive_restarts() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("app-updates.json");
        let mut prefs = Preferences::load(&path).unwrap();
        assert!(prefs.due(100));
        assert_eq!(prefs.source.order(), [Source::Github, Source::Gitee]);
        prefs.source = Source::Gitee;
        prefs.last_checked = Some(100);
        prefs.save(&path).unwrap();
        let mut reloaded = Preferences::load(&path).unwrap();
        assert_eq!(reloaded.source.order(), [Source::Gitee]);
        assert!(!reloaded.due(100 + DAY - 1));
        assert!(reloaded.due(100 + DAY));
        reloaded.auto = false;
        reloaded.save(&path).unwrap();
        assert!(!Preferences::load(&path).unwrap().due(100 + DAY * 2));
        assert!(serde_json::from_value::<Source>(json!("https://other.example/")).is_err());
    }

    #[test]
    fn online_and_cached_manifests_share_platform_version_and_signature_guards() {
        let mut context = mock_context(noop_assets());
        let config: Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        assert_eq!(config["plugins"]["updater"]["requireSignedVersion"], true);
        context
            .config_mut()
            .plugins
            .0
            .insert("updater".into(), config["plugins"]["updater"].clone());
        let app = mock_builder()
            .plugin(tauri_plugin_updater::Builder::new().build())
            .build(context)
            .unwrap();
        let target = tauri_plugin_updater::target().unwrap();
        // The original 0.1.0 release predates updater artifacts; this is not an error.
        for version in ["0.0.1", "0.1.0"] {
            let initial = json!({"version": version, "platforms": {}});
            assert!(restore(app.handle(), Source::Github, &initial)
                .unwrap()
                .is_none());
        }
        let url = Source::Github.package_url("2.0.0", &target).unwrap();
        let mut release = json!({"version":"2.0.0", "platforms":{(target.clone()):{
            "signature":"invalid", "url":url
        }}});
        let offer = restore(app.handle(), Source::Github, &release)
            .unwrap()
            .unwrap();
        assert!(offer.verify(b"signed data required").is_err());
        assert!(restore(app.handle(), Source::Gitee, &release).is_err());
        for other in [
            url.replace("github.com", "other.example"),
            url.replace("v2.0.0/", "v1.0.0/"),
            url.replace("stickerwu", "another"),
            format!("{url}?override=1"),
        ] {
            release["platforms"][&target]["url"] = json!(other);
            assert!(restore(app.handle(), Source::Github, &release).is_err());
        }
        for invalid in ["v2.0.0", "1.1.0-beta", "65536.0.0", "1.3.4+meta", "01.0.0"] {
            assert!(!stable_version(invalid));
        }
    }

    #[test]
    fn gitee_manifest_can_only_redirect_once_to_the_same_raw_path() {
        let source = Url::parse(Source::Gitee.endpoint().unwrap()).unwrap();
        let raw = Url::parse(
            "https://raw.giteeusercontent.com/stickerwu/signal-ledger/raw/main/updates/gitee.json",
        )
        .unwrap();
        let chain = std::slice::from_ref(&source);
        assert!(accepts_redirect(None, chain, &raw));
        let signed = raw.join("?signature=example.A_b-c=").unwrap();
        assert!(accepts_redirect(None, chain, &signed));
        assert!(accepts_redirect(
            None,
            chain,
            &raw.join("?signature=example.A_b-c%3D").unwrap()
        ));
        for invalid in [
            "?signature=", "?signature=a&external=1", "?signature=a&signature=b",
            "?signature=a#fragment", "?signature=a%26b", "github.json?signature=a",
            "https://raw.giteeusercontent.com.invalid/stickerwu/signal-ledger/raw/main/updates/gitee.json?signature=a",
        ] {
            assert!(!accepts_redirect(None, chain, &raw.join(invalid).unwrap()));
        }
        assert!(!accepts_redirect(
            None,
            &[source.clone(), raw.clone()],
            &signed
        ));
        assert!(!accepts_redirect(
            None,
            chain,
            &raw.join("github.json").unwrap()
        ));
        assert!(!accepts_redirect(
            None,
            chain,
            &raw.join("?external=1").unwrap()
        ));
        assert!(!accepts_redirect(
            None,
            chain,
            &Url::parse("https://foruda.gitee.com/package").unwrap()
        ));
        assert!(!accepts_redirect(None, &[source, raw.clone()], &raw));
    }

    #[test]
    fn gitee_release_may_use_one_project_attachment_before_the_cdn() {
        let target = tauri_plugin_updater::target().unwrap();
        let release = Url::parse(&Source::Gitee.package_url("2.0.1", &target).unwrap()).unwrap();
        let attachment =
            Url::parse("https://gitee.com/stickerwu/signal-ledger/attach_files/891/download")
                .unwrap();
        let cdn = Url::parse("https://foruda.gitee.com/package?expires=1").unwrap();
        let chain = std::slice::from_ref(&release);
        let source = Some(Source::Gitee);
        assert!(accepts_redirect(source, chain, &cdn));
        assert!(accepts_redirect(source, chain, &attachment));
        let filename = release.path().rsplit('/').next().unwrap();
        let named = Url::parse(&format!("{attachment}/{filename}")).unwrap();
        assert!(accepts_redirect(source, chain, &named));
        assert!(accepts_redirect(source, &[release.clone(), named], &cdn));
        assert!(accepts_redirect(
            source,
            &[release.clone(), attachment.clone()],
            &cdn
        ));
        assert!(!accepts_redirect(Some(Source::Github), chain, &attachment));
        for invalid in [
            format!("{attachment}/{filename}.other"),
            format!("{attachment}/{filename}?extra=1"),
            format!("{attachment}/other/{filename}"),
            attachment.as_str().replace("891", ""),
            attachment.as_str().replace("891", "a1"),
            attachment.as_str().replace("stickerwu", "other"),
            attachment.as_str().replace("https:", "http:"),
            attachment.as_str().replace("gitee.com", "user@gitee.com"),
            attachment.as_str().replace("gitee.com", "gitee.com:4433"),
        ] {
            let invalid = Url::parse(&invalid).unwrap();
            assert!(!accepts_redirect(source, chain, &invalid));
            assert!(!accepts_redirect(source, &[release.clone(), invalid], &cdn));
        }
        assert!(!accepts_redirect(
            source,
            &[release.clone(), cdn.clone()],
            &attachment
        ));
        assert!(!accepts_redirect(
            source,
            &[release, attachment, cdn.clone()],
            &cdn
        ));
    }

    #[test]
    fn redirect_must_stay_on_the_selected_forges_https_cdn() {
        for (source, host) in [
            (Source::Gitee, "foruda.gitee.com"),
            (Source::Github, "release-assets.githubusercontent.com"),
        ] {
            assert!(source.accepts_cdn(&Url::parse(&format!("https://{host}/asset")).unwrap()));
            for bad in [
                format!("http://{host}/"),
                format!("https://{host}.invalid/"),
                format!("https://{host}:444/"),
                format!("https://{host}@example.com/"),
            ] {
                assert!(!source.accepts_cdn(&Url::parse(&bad).unwrap()));
            }
        }
    }
}
