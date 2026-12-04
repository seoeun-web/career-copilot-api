//! 커리어 코파일럿 데스크탑 고양이
//!
//! - "pet" 창: 투명한 작은 창. 고양이가 화면 아래를 걸어 다닌다 (움직임은 src/pet.js).
//! - "chat" 창: 고양이를 누르거나 단축키(⌘/Ctrl+Shift+K)를 누르면 열린다. 웹 서비스를 그대로 띄우므로
//!   로그인·노션 연결·대화 기록이 웹과 같다. 이 창(원격 페이지)에는 앱 기능(IPC) 권한을 주지 않는다.
//! - 트레이(메뉴 막대) 아이콘: 열기, 고양이 보이기, 로그인 시 자동 실행, 종료.

use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, RunEvent, WebviewUrl, WebviewWindowBuilder,
    WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

/// 채팅 창에 띄울 웹 주소. 빌드할 때 CAREER_COPILOT_URL 환경변수로 바꿀 수 있다 (미리보기 배포 시험용).
fn service_url() -> &'static str {
    option_env!("CAREER_COPILOT_URL").unwrap_or("https://career-copilot-api.vercel.app")
}

/// 채팅 창 안에서 그대로 열어도 되는 주소: 서비스와 로그인(Supabase)뿐.
/// 그 밖의 링크(뉴스 기사, 노션 연결 화면 등)는 기본 브라우저로 연다.
/// 노션 연결도 브라우저로 보내는 이유: 앱 창(내장 웹뷰)에서는 구글 로그인이 막혀 노션에 로그인하지 못할 수 있다.
fn stays_in_app(u: &url::Url) -> bool {
    let service = url::Url::parse(service_url()).ok();
    let host = u.host_str().unwrap_or("");
    if u.scheme() != "https" {
        return u.scheme() == "about" || u.scheme() == "data" || u.scheme() == "blob";
    }
    if service.as_ref().and_then(|s| s.host_str()) == Some(host) {
        return true;
    }
    host.ends_with(".supabase.co")
}

fn chat_window(app: &AppHandle) -> tauri::Result<tauri::WebviewWindow> {
    if let Some(w) = app.get_webview_window("chat") {
        return Ok(w);
    }
    let url: url::Url = format!("{}/?app=desktop", service_url()).parse().expect("서비스 주소");
    let w = WebviewWindowBuilder::new(app, "chat", WebviewUrl::External(url))
        .title("커리어 코파일럿")
        .inner_size(440.0, 700.0)
        .min_inner_size(360.0, 480.0)
        .visible(false)
        .on_navigation(move |u| {
            if stays_in_app(u) {
                return true;
            }
            if matches!(u.scheme(), "https" | "http" | "mailto") {
                let _ = tauri_plugin_opener::open_url(u.as_str(), None::<&str>);
            }
            false
        })
        .build()?;

    // 닫기를 눌러도 앱은 끝내지 않고 창만 숨긴다 (대화는 그대로 남는다)
    let handle = w.clone();
    let app2 = app.clone();
    w.on_window_event(move |e| {
        if let WindowEvent::CloseRequested { api, .. } = e {
            api.prevent_close();
            let _ = handle.hide();
            let _ = app2.emit_to("pet", "chat-visibility", false);
        }
    });
    Ok(w)
}

/// 고양이 바로 위에 채팅 창을 띄운다 (화면 밖으로 나가지 않게)
fn place_near_pet(app: &AppHandle, chat: &tauri::WebviewWindow) {
    let (Some(pet), Ok(size)) = (app.get_webview_window("pet"), chat.outer_size()) else { return };
    let (Ok(pp), Ok(ps), Ok(Some(m))) = (pet.outer_position(), pet.outer_size(), pet.current_monitor()) else { return };
    let wa = m.work_area();
    let (w, h) = (size.width as i32, size.height as i32);
    let gap = (8.0 * m.scale_factor()) as i32;
    let min_x = wa.position.x;
    let max_x = wa.position.x + wa.size.width as i32 - w;
    let min_y = wa.position.y;
    let max_y = wa.position.y + wa.size.height as i32 - h;
    let x = (pp.x + ps.width as i32 / 2 - w / 2).clamp(min_x, max_x.max(min_x));
    let y = (pp.y - h - gap).clamp(min_y, max_y.max(min_y));
    let _ = chat.set_position(PhysicalPosition::new(x, y));
}

fn show_chat(app: &AppHandle) -> Result<(), String> {
    let w = chat_window(app).map_err(|e| e.to_string())?;
    if !w.is_visible().unwrap_or(false) {
        place_near_pet(app, &w);
    }
    w.show().map_err(|e| e.to_string())?;
    let _ = w.unminimize();
    w.set_focus().map_err(|e| e.to_string())?;
    let _ = app.emit_to("pet", "chat-visibility", true);
    Ok(())
}

fn hide_chat(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("chat") {
        let _ = w.hide();
    }
    let _ = app.emit_to("pet", "chat-visibility", false);
}

/// 고양이·트레이를 누를 때: 열려 있으면 닫고, 닫혀 있으면 연다
#[tauri::command]
fn toggle_chat(app: AppHandle) -> Result<(), String> {
    let visible = app.get_webview_window("chat").and_then(|w| w.is_visible().ok()).unwrap_or(false);
    if visible {
        hide_chat(&app);
        Ok(())
    } else {
        show_chat(&app)
    }
}

/// 단축키: 다른 창 뒤에 가려져 있으면 앞으로, 이미 보고 있으면 닫는다
fn hotkey_chat(app: &AppHandle) {
    let w = app.get_webview_window("chat");
    let visible = w.as_ref().and_then(|w| w.is_visible().ok()).unwrap_or(false);
    let focused = w.as_ref().and_then(|w| w.is_focused().ok()).unwrap_or(false);
    if visible && focused {
        hide_chat(app);
    } else {
        let _ = show_chat(app);
    }
}

#[tauri::command]
fn set_pet_visible(app: AppHandle, visible: bool) -> Result<(), String> {
    let pet = app.get_webview_window("pet").ok_or("고양이 창이 없어요")?;
    if visible {
        pet.show().map_err(|e| e.to_string())?;
        let _ = app.emit_to("pet", "pet-wake", ());
    } else {
        pet.hide().map_err(|e| e.to_string())?;
    }
    if let Some(item) = app.try_state::<PetMenuItem>() {
        let _ = item.0.set_text(if visible { "고양이 숨기기" } else { "고양이 보이기" });
    }
    Ok(())
}

#[tauri::command]
fn quit_app(app: AppHandle) {
    app.exit(0);
}

/// 처음 실행이면 true (환영 말풍선용). 설정 폴더에 표시 파일을 하나 만든다.
#[tauri::command]
fn first_run(app: AppHandle) -> bool {
    let Ok(dir) = app.path().app_config_dir() else { return false };
    let mark = dir.join("welcomed");
    if mark.exists() {
        return false;
    }
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::fs::write(&mark, b"1");
    true
}

struct PetMenuItem(MenuItem<tauri::Wry>);

fn hotkey() -> Shortcut {
    #[cfg(target_os = "macos")]
    let m = Modifiers::SUPER | Modifiers::SHIFT;
    #[cfg(not(target_os = "macos"))]
    let m = Modifiers::CONTROL | Modifiers::SHIFT;
    Shortcut::new(Some(m), Code::KeyK)
}

pub fn run() {
    let app = tauri::Builder::default()
        // 두 번 실행하면 새로 띄우지 않고 채팅 창을 연다 (반드시 첫 번째 플러그인)
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            let _ = show_chat(app);
        }))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, sc, ev| {
                    if ev.state() == ShortcutState::Pressed && *sc == hotkey() {
                        hotkey_chat(app);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![toggle_chat, set_pet_visible, quit_app, first_run])
        .setup(|app| {
            // 맥: Dock 에 아이콘을 띄우지 않는다 (메뉴 막대 아이콘만)
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);

            // 다른 앱이 이미 같은 단축키를 쓰면 등록이 실패할 수 있다: 고양이·트레이로는 계속 열 수 있으니 무시
            let _ = app.global_shortcut().register(hotkey());

            let h = app.handle();
            let open_i = MenuItem::with_id(h, "open", "에이전트 열기", true, None::<&str>)?;
            let pet_i = MenuItem::with_id(h, "pet", "고양이 숨기기", true, None::<&str>)?;
            let auto_on = app.autolaunch().is_enabled().unwrap_or(false);
            let auto_i = CheckMenuItem::with_id(h, "autostart", "컴퓨터 켤 때 자동 실행", true, auto_on, None::<&str>)?;
            let quit_i = MenuItem::with_id(h, "quit", "종료", true, None::<&str>)?;
            let sep = PredefinedMenuItem::separator(h)?;
            let menu = Menu::with_items(h, &[&open_i, &pet_i, &auto_i, &sep, &quit_i])?;
            app.manage(PetMenuItem(pet_i));

            let auto_check = auto_i.clone();
            TrayIconBuilder::with_id("main")
                .icon(app.default_window_icon().cloned().expect("앱 아이콘"))
                .tooltip("커리어 코파일럿")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(move |app, ev| match ev.id().as_ref() {
                    "open" => {
                        let _ = toggle_chat(app.clone());
                    }
                    "pet" => {
                        let shown = app
                            .get_webview_window("pet")
                            .and_then(|w| w.is_visible().ok())
                            .unwrap_or(true);
                        let _ = set_pet_visible(app.clone(), !shown);
                    }
                    "autostart" => {
                        let al = app.autolaunch();
                        let now = al.is_enabled().unwrap_or(false);
                        let _ = if now { al.disable() } else { al.enable() };
                        let _ = auto_check.set_checked(al.is_enabled().unwrap_or(false));
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                        let _ = toggle_chat(tray.app_handle().clone());
                    }
                })
                .build(app)?;

            // 채팅 창은 미리 만들어 둔다 (처음 누를 때 바로 뜨게). 실패해도 누를 때 다시 만든다.
            let _ = chat_window(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("앱을 시작하지 못했어요");

    app.run(|_app, ev| {
        // 창을 모두 닫아도 트레이에서 계속 돌아간다. "종료"(exit 코드 있음)만 실제로 끝낸다.
        if let RunEvent::ExitRequested { api, code, .. } = ev {
            if code.is_none() {
                api.prevent_exit();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::stays_in_app;

    fn u(s: &str) -> url::Url {
        s.parse().unwrap()
    }

    #[test]
    fn only_service_and_login_stay_in_the_app_window() {
        assert!(stays_in_app(&u("https://career-copilot-api.vercel.app/?app=desktop")));
        assert!(stays_in_app(&u("https://abc.supabase.co/auth/v1/verify")));
        assert!(stays_in_app(&u("about:blank")));
        // 기사·노션·비슷한 이름의 가짜 주소는 브라우저로
        assert!(!stays_in_app(&u("https://news.example.com/a")));
        assert!(!stays_in_app(&u("https://api.notion.com/v1/oauth/authorize")));
        assert!(!stays_in_app(&u("https://career-copilot-api.vercel.app.evil.example/")));
        assert!(!stays_in_app(&u("https://supabase.co.evil.example/")));
        assert!(!stays_in_app(&u("http://career-copilot-api.vercel.app/")));
    }
}
