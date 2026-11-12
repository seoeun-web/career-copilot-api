-- 텔레그램 알림 (app/notify.py). 두 표 모두 RLS on + 정책 없음 = 서버(service role)만 읽고 쓴다.
-- i
create table public.telegram_links (
  user_id uuid primary key references auth.users (id) on delete cascade,
  chat_id bigint not null unique,               -- 텔레그램 계정 하나는 사용자 한 명에게만
  morning_on boolean not null default true,
  morning_time time not null default '09:00',   -- 한국 시간
  last_morning_date date,                       -- 같은 날 두 번 보내지 않게
  linked_at timestamptz not null default now()
);
create table public.reminders (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  title text not null check (char_length(btrim(title)) between 2 and 200),
  remind_at timestamptz not null,
  sent_at timestamptz,
  created_at timestamptz not null default now()
);
create index reminders_due on public.reminders (remind_at) where sent_at is null;
create index reminders_user on public.reminders (user_id);
alter table public.telegram_links enable row level security;
alter table public.reminders enable row level security;
revoke all on public.telegram_links, public.reminders from anon, authenticated;
