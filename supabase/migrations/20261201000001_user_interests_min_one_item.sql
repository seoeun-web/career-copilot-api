-- 관심 항목 최소 개수 2 → 1 (홈페이지에서 분야 선택 없이 키워드를 하나씩 추가, 2026-12-01 사용자 결정).
-- 최대 4개·항목 글자 검사는 그대로. 표는 ~/paperclip-agents/supabase/migrations/20261127002154_career_briefing.sql 에서 만들었다.
alter table public.user_interests
  drop constraint user_interests_items_check,
  add constraint user_interests_items_check
    check (cardinality(items) between 1 and 4 and public.interest_items_ok(items));
