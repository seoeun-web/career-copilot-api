-- 등록한 시험의 공식 일정 변경 감지 (app/exams.py). 공식 일정은 사용자와 상관없이 같으므로 시험 이름당 한 행.
-- RLS on + 정책 없음 = 서버(service role)만 읽고 쓴다. 사용자 데이터가 아니라 공식 일정 캐시라 user_id가 없다.
-- 적용: Supabase 대시보드 → SQL Editor에 붙여 넣고 실행 (한 번만).
create table public.exam_watch (
  name text primary key check (char_length(btrim(name)) between 1 and 100),  -- 노션 '시험' 칸에 적힌 이름 (앞뒤 공백 정리)
  snapshot jsonb,                  -- 마지막으로 본 공식 일정 (올해·내년). 공식 API가 다루지 않는 시험이면 null
  checked_on date not null,        -- 하루 한 번만 조회
  changes jsonb not null default '[]'::jsonb,  -- changed_on에 찾은 변경 문구 목록
  changed_on date
);
alter table public.exam_watch enable row level security;
revoke all on public.exam_watch from anon, authenticated;
