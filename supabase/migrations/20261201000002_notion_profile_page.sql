-- 사용자가 지정한 노션 '기록 페이지'(경험·스펙을 정리한 페이지).
-- notion_user_context(app/notion_profile.py)는 이 페이지와 하위 페이지만 읽어, 공부 노트나 에이전트가 만든 메모가
-- 경력 근거로 섞이지 않게 한다. 비어 있으면 허용된 페이지 중 에이전트가 만든 페이지를 빼고 읽는다.
-- 다시 연결하면 워크스페이스·허용 페이지가 바뀔 수 있어 지운다 (할 일·일정 DB와 같음).
alter table public.notion_connections
  add column profile_page_id text;
