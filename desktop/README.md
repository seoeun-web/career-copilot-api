# 커리어 코파일럿 데스크탑 고양이

화면 아래를 걸어 다니는 고양이. 누르면 에이전트 창(웹 서비스와 같은 계정)이 열린다. Tauri 2.

## 개발

```bash
cd desktop
npm ci
npx tauri dev          # 실행
cd src-tauri && cargo test
```

채팅 창 주소는 빌드할 때 `CAREER_COPILOT_URL` 로 바꿀 수 있다 (기본: 운영 주소).

## 설치 파일

`.github/workflows/desktop-release.yml` 이 만든다.
- PR: 맥 `.dmg`, 윈도우 `.exe`, 리눅스 `.AppImage` 를 Actions 결과물(Artifacts)로 남긴다
- `desktop-v*` 태그: 같은 파일을 Supabase Storage `downloads` 버킷에 올린다 → `/download/{mac,windows,linux}`

## 리눅스: Hyprland(Omarchy 등)

앱은 리눅스에서 스스로 XWayland(`GDK_BACKEND=x11`)로 뜬다. Wayland 에서는 앱이 창 위치를 정할 수 없어 고양이가 걷지 못하기 때문이다.
타일링 창 관리자는 고양이 창을 타일로 깔아 버리므로 `~/.config/hypr/hyprland.conf` 끝에 아래를 넣는다.

```ini
# 커리어 코파일럿 고양이: 떠 있고, 모든 작업 공간에 보이고, 테두리·그림자 없이
windowrule = float, title:^(커리어 코파일럿 고양이)$
windowrule = pin, title:^(커리어 코파일럿 고양이)$
windowrule = noborder, title:^(커리어 코파일럿 고양이)$
windowrule = noshadow, title:^(커리어 코파일럿 고양이)$
windowrule = noblur, title:^(커리어 코파일럿 고양이)$
# 에이전트 창은 떠 있는 작은 창으로
windowrule = float, title:^(커리어 코파일럿)$
# 단축키: 앱을 한 번 더 실행하면 에이전트 창이 열린다 (XWayland 앱은 전역 단축키를 못 받음)
bind = SUPER SHIFT, K, exec, ~/Applications/CareerCopilot-linux.AppImage
```

`hyprctl reload` 후 앱을 다시 켠다. Hyprland 버전에 따라 규칙 문법이 다르면 `hyprctl configerrors` 로 확인한다.
