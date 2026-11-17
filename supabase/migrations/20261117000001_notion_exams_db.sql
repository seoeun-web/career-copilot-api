-- 웹 '시험 등록'과 캘린더가 쓰는 사용자 노션 '시험' 데이터베이스.
-- 노션 검색은 새 DB를 몇 분 늦게 보여 줘서, 첫 등록 직후 다시 등록하면 DB가 또 생기고 캘린더가 비어 보였다.
-- 처음 찾았거나 만든 DB를 기억해 그 DB에만 읽고 쓴다. 다시 연결하면 지운다 (일정 DB와 같음).
alter table public.notion_connections
  add column exams_database_id text,
  add column exams_data_source_id text;
