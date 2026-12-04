// 윈도우 배포판에서 콘솔 창이 같이 뜨지 않게
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // 리눅스 Wayland(Hyprland 등)에서는 앱이 자기 창 위치를 정할 수 없어 고양이가 걷지 못한다.
    // XWayland(X11)로 띄우면 창 위치를 옮길 수 있다. 사용자가 직접 정했으면 그대로 둔다.
    #[cfg(target_os = "linux")]
    {
        if std::env::var_os("GDK_BACKEND").is_none() {
            std::env::set_var("GDK_BACKEND", "x11");
        }
        // AppImage 의 WebKitGTK 가 일부 그래픽 드라이버에서 빈 창으로 뜨는 문제 방지
        if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
            std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
        }
    }
    career_copilot_desktop_lib::run()
}
