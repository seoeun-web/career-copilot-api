-- 사용자별 노션 연결 (Notion 공개 통합 OAuth).
-- 토큰은 서버가 NOTION_TOKEN_KEY(Fernet)로 암호화해서 넣는다. DB가 유출돼도 키 없이는 못 쓴다.
-- RLS를 켜고 정책을 하나도 만들지 않는다 → anon·authenticated는 읽기·쓰기 모두 불가, 서버(service_role)만 접근.
-- 브라우저는 서버 API(GET /notion/connection)로 연결 여부·워크스페이스 이름만 받는다.
-- 회원 탈퇴 시 on delete cascade로 같이 지워진다.

create table public.notion_connections (
  user_id uuid primary key references auth.users (id) on delete cascade,
  workspace_id text not null,
  workspace_name text,
  bot_id text not null,
  access_token_enc text not null,
  refresh_token_enc text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.notion_connections enable row level security;
revoke all on public.notion_connections from anon, authenticated;

create trigger notion_connections_touch before update on public.notion_connections
  for each row execute function public.touch_updated_at();
