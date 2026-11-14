-- 시험 공지 감시 2단계 (app/notice_watch.py): 공식 API가 다루지 않는 시험의 노션 '링크' 페이지 공지 목록. URL당 한 행.
-- RLS on + 정책 없음 = 서버(service role)만. 공개 웹페이지의 공지 제목·링크만 저장한다 (사용자 정보 없음).
-- 적용: Supabase 대시보드 → SQL Editor에 붙여 넣고 실행 (한 번만).
create table public.exam_pages (
  url text primary key check (char_length(url) between 8 and 2000),
  watchable boolean not null,
  reason text,                                  -- 자동 감시 불가 이유 (사용자에게 그대로 보여 줌)
  seen jsonb not null default '[]'::jsonb,      -- 이미 본 공지 키 (최근 300개)
  checked_on date not null,                     -- 하루 한 번만 읽기
  new_items jsonb not null default '[]'::jsonb, -- new_on에 찾은 새 공지 [{title, url}]
  new_on date
);
alter table public.exam_pages enable row level security;
revoke all on public.exam_pages from anon, authenticated;
