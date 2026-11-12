-- 홈 화면 "할 일"이 쓰는 사용자 노션 데이터베이스 (처음 할 일을 추가할 때 서버가 만든다).
-- 노션 연결을 해제하면 행이 지워지므로 함께 사라지고, 다시 연결하면 새로 만든다.
alter table public.notion_connections
  add column todo_database_id text,
  add column todo_data_source_id text;
