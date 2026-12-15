-- 텔레그램 아침 리포트 꾸미기 (app/notify.py normalize_prefs). 빈 값 = 기본 리포트(예전과 같음).
-- 서버는 이 열이 없어도 기본값으로 리포트를 보낸다 (마이그레이션 전에 배포돼도 알림이 멈추지 않게).
alter table public.telegram_links
  add column if not exists report_prefs jsonb not null default '{}'::jsonb,
  add column if not exists test_sent_at timestamptz;  -- '지금 보내 보기' 2분 간격
-- 서버가 남기는 리포트 상태: briefing_sent(보낸 주간 브리핑 기준일), offered_on(브리핑 제안한 날)
alter table public.telegram_links add column if not exists report_state jsonb not null default '{}'::jsonb;
