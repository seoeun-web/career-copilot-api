-- 노션 쓰기 전 사람 확인(HITL). 에이전트는 바로 쓰지 않고 여기 한 줄을 남기고, 사람이 홈페이지에서
-- 승인(approve)·거절(reject)해야 실제로 노션에 반영된다. app/pending_actions.py 참고.
--
-- params: 승인됐을 때 그대로 실행할 원래 호출 값 (agent_token은 빼고 저장한다 — 승인 실행은 이 사용자의
--   노션 토큰을 로그인 세션으로 다시 가져와서 한다. agent_token을 저장해 두면 만료 전까지 재사용될 수 있다).
-- preview: 확인 카드에 보여줄 안전한 요약 (지워질 블록 앞부분, 대상 페이지 제목 등). 본문 전체·토큰은 없다.
-- status: 서버 코드가 `status='pending'` 조건으로만 승인·거절을 반영해, 두 번 눌러도 한 번만 실행되게 한다
--   (PostgREST의 단일 UPDATE 문이 원자적이라 동시 요청도 하나만 그 조건을 통과한다).
-- expires_at: 10분. 지나면 승인 칸의 조건(expires_at > now())에 걸려 더 이상 승인되지 않는다.
-- executed_at·result: 실제로 노션에 쓴 뒤 기록 (승인했어도 노션 쪽 오류로 실행이 실패할 수 있다).
-- notified_at: 다음 대화에서 결과를 한 번 알려준 뒤 기록 (중복 안내 방지).
create table public.pending_actions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  kind text not null check (kind in ('notion_create', 'notion_note', 'notion_edit', 'notion_move',
                                     'notion_schedule_save', 'notion_schedule_edit')),
  action text,
  params jsonb not null,
  preview jsonb not null,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected')),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  executed_at timestamptz,
  result jsonb,
  notified_at timestamptz
);

alter table public.pending_actions enable row level security;
revoke all on public.pending_actions from anon, authenticated;
-- 본인 확인 대기 작업만: 읽기(확인 카드 다시 그릴 때)와 상태 바꾸기(승인·거절). 실제 실행은 서버 코드가
-- service_role로 판단하므로(expires_at·status 조건은 코드가 쿼리에 붙인다), 여기 정책은 "내 것만"만 막아 주면 된다.
grant select, update on public.pending_actions to authenticated;
create policy pending_actions_select_own on public.pending_actions
  for select to authenticated using (user_id = auth.uid());
create policy pending_actions_update_own on public.pending_actions
  for update to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

-- "같은 대화 턴에서 웹 도구(뉴스 검색·읽기)를 먼저 불렀는가"를 보려고 기록하는 시각 하나.
-- 도구 호출은 서로 다른 HTTP 요청이고 Dify가 대화 턴 경계를 안 알려주므로, "최근 N분 안에 웹 도구를
-- 불렀다"를 같은 턴의 근사로 쓴다(app/pending_actions.py의 WEB_TOOL_WINDOW). 사람이 쓰는 값이 아니라
-- 서버만 읽고 쓴다.
-- in_stream: 홈페이지 스트림(/agent/chat/stream)이 이번 턴에 웹 도구 이벤트를 봤으면 true, 스트림이 끝나면 false.
create table public.web_tool_calls (
  user_id uuid primary key references auth.users (id) on delete cascade,
  called_at timestamptz not null,
  in_stream boolean not null default false
);

alter table public.web_tool_calls enable row level security;
revoke all on public.web_tool_calls from anon, authenticated;
