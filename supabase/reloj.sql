-- RecuerdaMed · reloj de recordatorios en Supabase
-- Pégalo en Supabase → SQL Editor y ejecútalo UNA vez, después de desplegar la app en Vercel.
-- Antes, reemplaza:
--   TU-APP.vercel.app  → la dirección de tu app en Vercel
--   TU_CRON_SECRET     → el valor de CRON_SECRET (está en tu archivo .env.produccion)

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- Cada minuto, Supabase le pide a la app que envíe los recordatorios que tocan.
select cron.schedule(
  'recuerdamed-recordatorios',
  '* * * * *',
  $$
  select net.http_post(
    url := 'https://TU-APP.vercel.app/api/cron/tick',
    headers := jsonb_build_object('Content-Type', 'application/json', 'X-Cron-Secret', 'TU_CRON_SECRET'),
    body := '{}'::jsonb,
    timeout_milliseconds := 30000
  );
  $$
);

-- Limpieza diaria del registro de llamadas de pg_net (para que no crezca sin fin).
select cron.schedule(
  'recuerdamed-limpieza',
  '15 3 * * *',
  $$ delete from net._http_response where created < now() - interval '2 days'; $$
);

-- Para comprobar que funciona (debería aparecer una fila nueva cada minuto con status_code 200):
--   select id, status_code, created from net._http_response order by created desc limit 5;
-- Para detenerlo:
--   select cron.unschedule('recuerdamed-recordatorios');
