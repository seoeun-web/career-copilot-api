-- 데스크탑 고양이 앱 설치 파일을 두는 공개 버킷.
-- 누구나 읽을 수 있고(다운로드), 올리기는 service_role(GitHub Actions의 desktop-release 워크플로)만 한다.
-- storage.objects 에 쓰기 정책을 따로 만들지 않으므로 anon·로그인 사용자는 올리거나 지울 수 없다.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('downloads', 'downloads', true, 52428800, array['application/octet-stream', 'application/x-apple-diskimage', 'application/vnd.microsoft.portable-executable', 'application/x-msdownload'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;
