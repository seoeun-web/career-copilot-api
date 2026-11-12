-- 1분마다 Vercel /cron/tick 을 부르는 예약 (텔레그램 알림·아침 리포트). Supabase SQL 편집기에서 한 번 실행.
-- <CRON_SECRET> 자리에 Vercel 환경변수 CRON_SECRET과 같은 값을 넣는다. 값은 Vault에만 저장되고 이 파일에는 남기지 않는다.
create extension if not exists pg_cron;
create extension if not exists pg_net;
select vault.create_secret('<CRON_SECRET>', 'cron_secret', 'Vercel /cron/tick 호출용');
select cron.schedule('career-copilot-notify-tick', '* * * * *', $$
  select net.http_post(
    url := 'https://career-copilot-api.vercel.app/cron/tick',
    headers := jsonb_build_object('Authorization', 'Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'cron_secret'))
  );
$$);
-- 끄기: select cron.unschedule('career-copilot-notify-tick');
-- 확인: select * from cron.job_run_details order by start_time desc limit 5;
