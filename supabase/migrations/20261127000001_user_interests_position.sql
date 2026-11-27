-- 2026-11-27 Supabase MCP로 적용 (이력 version 20261127025834, name user_interests_position).
-- 커리어 브리핑 관심사의 분야 순서 (홈페이지: 한 사용자가 분야를 최대 3개 고름).
-- user_interests 표는 ~/paperclip-agents/supabase/migrations/20261127002154_career_briefing.sql 에서 만들었다.
-- position 1~3 + (사용자, 순서) 중복 금지 → 분야 3개 상한도 이 제약으로 막힌다 (트리거 불필요).
-- 텔레그램 아침 뉴스·최신 뉴스 기본 검색어는 이 순서로 고른다.
-- 기본값 1: 분야를 하나만 저장하는 기존 코드·시험은 그대로 동작한다. 두 번째 분야부터는 서버가 비어 있는 가장 작은 번호를 준다.
-- deferrable initially immediate: 한 문장 안에서 두 분야의 번호를 맞바꿀 수 있게 (문장 끝에 검사).
alter table public.user_interests
  add column position smallint not null default 1 check (position between 1 and 3),
  add constraint user_interests_user_position_key unique (user_id, position) deferrable initially immediate;
