-- 커리어 코파일럿 사용자 데이터 (Supabase).
-- 모든 테이블 RLS: 로그인한 사용자(authenticated)는 본인 행만 읽기·쓰기, anon은 접근 불가.
-- 회원 탈퇴: 서버가 service_role로 auth.users 행을 지우면 on delete cascade로 아래 테이블 행이 모두 지워진다.
-- 적용: Supabase 대시보드 → SQL Editor에 이 파일 전체를 붙여 넣고 실행 (한 번만).

-- ---------- 테이블 ----------
create table public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  display_name text check (char_length(display_name) <= 40),
  privacy_agreed_at timestamptz,            -- 개인정보처리방침 동의 시각 (가입 때 동의 체크하면 트리거가 기록)
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.user_keywords (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  keyword text not null check (char_length(btrim(keyword)) between 1 and 30),
  category text not null check (category ~ '^[a-z_]{1,20}$'),  -- 값 목록은 서버 config/news_categories.json (DB에 고정하지 않음)
  created_at timestamptz not null default now(),
  unique (user_id, keyword, category)
);

create table public.user_certificates (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  name text not null check (char_length(btrim(name)) between 1 and 40),
  created_at timestamptz not null default now(),
  unique (user_id, name)
);

create table public.user_settings (
  user_id uuid primary key default auth.uid() references auth.users (id) on delete cascade,
  region text check (char_length(region) <= 10),                       -- 훈련 추천 시·도
  training_max_months smallint check (training_max_months between 1 and 24),
  training_offline_only boolean not null default false,
  news_days smallint not null default 30 check (news_days between 1 and 90),
  updated_at timestamptz not null default now()
);

-- ---------- 사용자당 개수 제한 ----------
create function public.enforce_row_limit() returns trigger
language plpgsql set search_path = '' as $$
declare
  n integer;
begin
  execute format('select count(*) from %I.%I where user_id = $1', tg_table_schema, tg_table_name) into n using new.user_id;
  if n >= tg_argv[0]::integer then
    raise exception '%: 사용자당 최대 %개', tg_table_name, tg_argv[0] using errcode = 'check_violation';
  end if;
  return new;
end $$;

create trigger user_keywords_limit before insert on public.user_keywords
  for each row execute function public.enforce_row_limit('20');
create trigger user_certificates_limit before insert on public.user_certificates
  for each row execute function public.enforce_row_limit('10');

-- ---------- updated_at ----------
create function public.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end $$;

create trigger profiles_touch before update on public.profiles for each row execute function public.touch_updated_at();
create trigger user_settings_touch before update on public.user_settings for each row execute function public.touch_updated_at();

-- ---------- 가입하면 profiles·user_settings 행 생성 ----------
create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, privacy_agreed_at)
  values (new.id, case when coalesce(new.raw_user_meta_data ->> 'privacy_agreed', '') = 'true' then now() end);
  insert into public.user_settings (user_id) values (new.id);
  return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------- RLS ----------
alter table public.profiles enable row level security;
alter table public.user_keywords enable row level security;
alter table public.user_certificates enable row level security;
alter table public.user_settings enable row level security;

-- anon(로그인 안 함)은 테이블 권한 자체를 뺀다 (정책도 없지만 이중으로)
revoke all on public.profiles, public.user_keywords, public.user_certificates, public.user_settings from anon;

create policy "profiles: 본인 조회" on public.profiles for select to authenticated using ((select auth.uid()) = id);
create policy "profiles: 본인 수정" on public.profiles for update to authenticated
  using ((select auth.uid()) = id) with check ((select auth.uid()) = id);

create policy "keywords: 본인 조회" on public.user_keywords for select to authenticated using ((select auth.uid()) = user_id);
create policy "keywords: 본인 추가" on public.user_keywords for insert to authenticated with check ((select auth.uid()) = user_id);
create policy "keywords: 본인 수정" on public.user_keywords for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy "keywords: 본인 삭제" on public.user_keywords for delete to authenticated using ((select auth.uid()) = user_id);

create policy "certificates: 본인 조회" on public.user_certificates for select to authenticated using ((select auth.uid()) = user_id);
create policy "certificates: 본인 추가" on public.user_certificates for insert to authenticated with check ((select auth.uid()) = user_id);
create policy "certificates: 본인 수정" on public.user_certificates for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy "certificates: 본인 삭제" on public.user_certificates for delete to authenticated using ((select auth.uid()) = user_id);

create policy "settings: 본인 조회" on public.user_settings for select to authenticated using ((select auth.uid()) = user_id);
create policy "settings: 본인 추가" on public.user_settings for insert to authenticated with check ((select auth.uid()) = user_id);
create policy "settings: 본인 수정" on public.user_settings for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
