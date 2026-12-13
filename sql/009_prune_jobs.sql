-- ═══════════════════════════════════════════════════════════════════════
-- تنضيف جدول jobs — بيتنادى كل يوم من src.prune (التشغيلة اليومية).
--
-- 13 ديسمبر: Supabase قفل المشروع كله (exceed_db_size_quota) لأن jobs
-- وصل 1.14GB من 500MB. 285 ألف وظيفة، 168 ألف منهم اختفوا من مواقعهم
-- من أكتر من 14 يوم، والوصف لوحده (TOAST) كان 725MB. مفيش حاجة كانت
-- بتمسح.
--
-- القاعدة: أي وظيفة ليها صف في جدول تاني (تقييم، محاولة تقييم، إرسال
-- تليجرام، تقديم، طلب موافقة، مستند) مابتتلمسش — الـFK عليهم CASCADE،
-- فمسحها كان هيمسح تاريخك.
--
--   1. امسح اللي مااتشافتش من stale_days يوم (اتشالت من الموقع)
--   2. شيل الوصف من اللي عدّى على أول ظهورها strip_days يوم: التقييم
--      بيبص على آخر 7 أيام بس (SCORE_MAX_DAYS)، فالوصف بعدها مالوش لازمة.
--      الصف نفسه بيفضل علشان البصمة (content_hash) تمنع إنها ترجع "جديدة".
--
-- شغّله مرة واحدة في Supabase → SQL Editor. آمن لو اتشغّل تاني.
-- ═══════════════════════════════════════════════════════════════════════

create or replace function prune_jobs(stale_days int default 14,
                                      strip_days int default 14,
                                      max_rows  int default 20000)
returns json
language plpgsql
security definer
set search_path = public
set statement_timeout = '5min'
as $$
declare
    deleted  int;
    stripped int;
begin
    create temp table if not exists _keep (job_id bigint primary key) on commit drop;
    insert into _keep
        select job_id from scores               where job_id is not null
        union select job_id from score_attempts       where job_id is not null
        union select job_id from deliveries           where job_id is not null
        union select job_id from applications         where job_id is not null
        union select job_id from approval_requests    where job_id is not null
        union select job_id from application_documents where job_id is not null
    on conflict do nothing;

    delete from jobs where id in (
        select j.id from jobs j
        where j.last_seen_at < now() - make_interval(days => stale_days)
          and not exists (select 1 from _keep k where k.job_id = j.id)
        limit max_rows);
    get diagnostics deleted = row_count;

    update jobs set description = null where id in (
        select j.id from jobs j
        where j.description is not null
          and j.first_seen_at < now() - make_interval(days => strip_days)
          and not exists (select 1 from _keep k where k.job_id = j.id)
        limit max_rows);
    get diagnostics stripped = row_count;

    return json_build_object('deleted', deleted, 'stripped', stripped);
end;
$$;

revoke all on function prune_jobs(int, int, int) from public, anon, authenticated;
