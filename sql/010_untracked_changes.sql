-- ═══════════════════════════════════════════════════════════════════════
-- اللي اتعمل في الداتابيز القديمة على طول (Management API) ومكانش في
-- ملفات المشروع: جدول contacts (الدعوات)، جدول comments (الكومنتات)،
-- وأعمدة زيادة في deliveries وscores وapplications وcompanies.
--
-- 14 ديسمبر: اتجمع من سجل الشاتات لما اتنقلنا لمشروع Supabase جديد
-- (القديم اتقفل لأن الداتابيز عدّت 500MB). آمن لو اتشغّل تاني.
-- ═══════════════════════════════════════════════════════════════════════



alter table deliveries add column if not exists bullet_ids text[];
comment on column deliveries.bullet_ids is
  'النقط اللي اتاختارت للـ CV. هنا مش في applications — deliveries هي إحنا بعتنا إيه، applications هي هو قرر إيه.';




-- الشريحة 7 — الـ refuter وتأكيد التقديم

alter table scores add column if not exists refuter_score  int;
alter table scores add column if not exists refuter_notes  text;
alter table scores add column if not exists refuter_model  text;
alter table scores add column if not exists cv_version     text;

comment on column scores.score_initial is 'التقييم الأول';
comment on column scores.refuter_score is 'تقييم النداء المخاصم';
comment on column scores.score_final   is 'الأقل من الاتنين — الخطأ في الاتجاه الآمن';
comment on column scores.cv_version    is 'بصمة cv.yaml وقت التقييم';

create index if not exists scores_cv_version_idx on scores (cv_version);

-- المتابعة: مين اتسأل وامتى، عشان مانسألش مرتين
alter table applications add column if not exists asked_at timestamptz;

comment on column applications.confirmed is
  'رد على سؤال "خلّصت تقديم؟". null = لسه ماتسألش · false = بدأ وماكملش';

create index if not exists applications_pending_idx
  on applications (decided_at) where status = 'applied' and confirmed is null;




-- الشريحة 8 — تتبّع النتايج

alter table applications add column if not exists outcome_asked_at timestamptz;

comment on column applications.outcome is
  'النتيجة الفعلية. مع confirmed دي الحقيقة الأرضية اللي بنقيس عليها.';
comment on column applications.outcome_asked_at is
  'امتى سألنا عن النتيجة — بيمنع السؤال المتكرر';

-- الطابور: تقديمات مؤكدة من غير نتيجة
create index if not exists applications_outcome_pending_idx
  on applications (decided_at)
  where confirmed = true and outcome is null;




-- الشريحة 9 — جهات الاتصال والدعوات

create table if not exists contacts (
    id            bigserial primary key,

    -- الرابط هو الهوية. LinkedIn بيغيّر الأسماء المعروضة، والرابط ثابت.
    profile_url   text not null,
    profile_key   text not null,      -- الجزء المميز من الرابط، مطبّع

    name          text,
    headline      text,
    company       text,
    location      text,

    -- pending  = الدعوة اتبعتت
    -- accepted = قبل
    -- skipped  = الفلتر رفضه
    -- failed   = الإرسال فشل
    status        text not null default 'pending',

    source        text,               -- من فين لقيناه
    invited_at    timestamptz,
    responded_at  timestamptz,
    note          text,

    first_seen_at timestamptz not null default now(),

    -- الضمانة الحقيقية: مستحيل نبعت لنفس الشخص مرتين حتى لو الكود غلط
    constraint contacts_key_uniq unique (profile_key),
    constraint contacts_status_ck
        check (status in ('pending','accepted','skipped','failed','withdrawn'))
);

create index if not exists contacts_status_idx  on contacts (status, invited_at desc);
create index if not exists contacts_invited_idx on contacts (invited_at desc)
    where invited_at is not null;

alter table contacts enable row level security;

-- سلاج الشركة على LinkedIn — بيتحل مرة واحدة وبيفضل
alter table companies add column if not exists linkedin_slug text;
comment on column companies.linkedin_slug is
  'سلاج صفحة الشركة. تاب People بتاعها مش داخل في سقف البحث.';




-- الشريحة 10 — الكومنتات

create table if not exists comments (
    id           bigserial primary key,

    post_url     text not null,
    post_key     text not null,      -- معرّف المنشور، مطبّع
    author       text,
    author_url   text,
    post_excerpt text,

    -- celebration = وظيفة جديدة أو إنجاز
    -- technical   = منشور تقني
    kind         text not null default 'technical',
    lang         text not null default 'en',

    body         text not null,      -- الكومنت المقترح
    words        int  not null,

    -- proposed = مستني موافقتك
    -- approved = وافقت، مستني النشر
    -- posted   = اتنشر
    -- rejected = رفضت
    -- expired  = عدت الصلاحية قبل ما تقرر
    status       text not null default 'proposed',

    proposed_at  timestamptz not null default now(),
    expires_at   timestamptz not null,
    decided_at   timestamptz,
    posted_at    timestamptz,
    message_id   bigint,
    error        text,

    -- منشور واحد = كومنت واحد. مستحيل نعلّق مرتين على نفس البوست.
    constraint comments_post_uniq unique (post_key),
    constraint comments_status_ck
        check (status in ('proposed','approved','posted','rejected','expired')),
    constraint comments_words_ck check (words between 1 and 13)
);

create index if not exists comments_status_idx on comments (status, proposed_at desc);
create index if not exists comments_expiry_idx on comments (expires_at)
    where status in ('proposed','approved');

alter table comments enable row level security;

