-- Supabase / PostgreSQL schema for X自動運用システム
-- 要件: UUID自動生成, 外部キー制約, timestamptzのデフォルト値

create extension if not exists pgcrypto;

create table if not exists accounts (
    id uuid primary key default gen_random_uuid(),
    username text not null unique,
    display_name text not null,
    phase text not null default 'launch' check (phase in ('shadowban_recovery', 'launch', 'growth')),
    prohibited_rules text[] not null default '{}',
    settings jsonb not null default '{}'::jsonb,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists ai_action_models (
    id uuid primary key default gen_random_uuid(),
    action_name text not null unique,
    ai_provider text not null,
    ai_model text not null,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists posts (
    id uuid primary key default gen_random_uuid(),
    account_id uuid not null references accounts(id) on update cascade on delete cascade,
    content text not null,
    media_path text,
    is_checked boolean not null default false,
    is_posted boolean not null default false,
    likes_count integer not null default 0,
    replies_count integer not null default 0,
    reposts_count integer not null default 0,
    impressions_count integer not null default 0,
    posted_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists schedules (
    id uuid primary key default gen_random_uuid(),
    account_id uuid not null references accounts(id) on update cascade on delete cascade,
    post_id uuid not null unique references posts(id) on update cascade on delete cascade,
    scheduled_at timestamptz not null,
    status text not null default 'pending' check (status in ('pending', 'processing', 'posted', 'failed', 'cancelled')),
    executed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists knowledge (
    id uuid primary key default gen_random_uuid(),
    account_id uuid references accounts(id) on update cascade on delete cascade,
    scope text not null check (scope in ('global', 'specific')),
    confidence text not null default 'hypothesis' check (confidence in ('hypothesis', 'mid', 'high')),
    hypothesis text not null,
    verification_result text,
    last_validated_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (scope = 'global' and account_id is null)
        or (scope = 'specific' and account_id is not null)
    )
);

create table if not exists notifications (
    id uuid primary key default gen_random_uuid(),
    account_id uuid references accounts(id) on update cascade on delete set null,
    level text not null default 'info' check (level in ('info', 'warning', 'error')),
    title text not null,
    message text not null,
    is_read boolean not null default false,
    created_at timestamptz not null default now()
);

create index if not exists idx_posts_account_created_at on posts (account_id, created_at desc);
create index if not exists idx_posts_is_posted on posts (is_posted);
create index if not exists idx_schedules_scheduled_at_status on schedules (scheduled_at, status);
create index if not exists idx_knowledge_scope_confidence on knowledge (scope, confidence);
create index if not exists idx_notifications_account_created_at on notifications (account_id, created_at desc);
