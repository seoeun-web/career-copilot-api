-- 에이전트 일정 저장(notion_schedule_*)이 쓰는 사용자 노션 '일정' 데이터베이스.
-- 처음 찾았거나 만든 DB를 기억해 그 DB에만 읽고 쓴다 (같은 칸 구성의 DB가 여럿 허용돼도 섞이지 않게).
-- 다시 연결하면 지우고 새 연결에서 다시 찾는다 (할 일 DB와 같음).
alter table public.notion_connections
  add column records_database_id text,
  add column records_data_source_id text;
