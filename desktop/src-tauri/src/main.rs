// 윈도우 배포판에서 콘솔 창이 같이 뜨지 않게
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    career_copilot_desktop_lib::run()
}
