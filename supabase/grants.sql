-- Let the update jobs (service_role key, used only in GitHub Actions) write the content tables.
-- Newer Supabase projects no longer grant table privileges to service_role automatically,
-- so without this the news load fails with "permission denied for table news" (42501).
-- Run once in Supabase: Dashboard > SQL Editor > New query > paste > Run. Safe to run again.
grant usage on schema public to service_role;
grant select, insert, update, delete on public.news, public.companies, public.regions, public.meta to service_role;
