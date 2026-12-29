import { NavLink, Navigate, Outlet, Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Boxes, ClipboardList, FolderSync, Gauge, LayoutDashboard, SlidersHorizontal, Users } from 'lucide-react';
import { useAuthStore } from '@/stores/authStore';
import { fetchAdminModels, fetchAdminSettings, fetchAdminUsers } from '@/api/admin';
import { PostureStrip } from '@/features/admin/components/PostureStrip';
import { cn } from '@/lib/utils';

const SECTIONS = [
    { to: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { to: 'models', label: 'Models', icon: Boxes },
    { to: 'tiers', label: 'Tiers', icon: Gauge },
    { to: 'users', label: 'Users', icon: Users },
    { to: 'files', label: 'Files', icon: FolderSync },
    { to: 'settings', label: 'Settings', icon: SlidersHorizontal },
    { to: 'audit', label: 'Audit', icon: ClipboardList },
] as const;

/**
 * Counts shown against each section. The Settings count is deliberately the
 * number of *overrides*, not the number of settings — the interesting quantity
 * on this surface is how far production has drifted, not how many knobs exist.
 */
function useRailCounts(enabled: boolean) {
    // `enabled` matters: the rules of hooks force these to run before the
    // role check below can return a redirect, so without it a non-admin's
    // browser fires three admin requests that all 403 on the way out.
    const models = useQuery({
        queryKey: ['admin', 'models'],
        queryFn: fetchAdminModels,
        enabled,
    });
    const settings = useQuery({
        queryKey: ['admin', 'settings'],
        queryFn: fetchAdminSettings,
        enabled,
    });
    const users = useQuery({
        queryKey: ['admin', 'users', { q: '', offset: 0 }],
        queryFn: () => fetchAdminUsers({ limit: 1 }),
        enabled,
    });

    const overrides = settings.data?.filter((s) => s.is_overridden).length ?? 0;

    return {
        models: models.data?.length,
        users: users.data?.total,
        settings: overrides || undefined,
        settingsFlagged: overrides > 0,
    } as const;
}

export function AdminLayout() {
    const user = useAuthStore((s) => s.user);
    const isAdmin = user?.role === 'admin';
    const counts = useRailCounts(isAdmin);

    // Cosmetic only — it hides the console from people who cannot use it.
    // Every actual check is server-side in `require_admin`; this guard exists
    // so a non-admin gets a redirect instead of a screen full of 403s.
    if (user && !isAdmin) {
        return <Navigate to="/library" replace />;
    }

    return (
        <div className="admin-scope flex h-screen overflow-hidden bg-[hsl(var(--admin-deck))]">
            {/* The reading app has light chrome. This is the same product with
                the lights turned around — you are behind the counter now. */}
            <nav
                aria-label="Admin sections"
                className="hidden w-56 shrink-0 flex-col bg-[hsl(var(--admin-ink))] text-slate-300 md:flex"
            >
                <div className="border-b border-white/10 px-5 py-5">
                    <span className="admin-eyebrow block text-slate-500">Paperstack</span>
                    <span className="mt-1.5 block text-[0.9375rem] font-semibold tracking-tight text-white">
                        Operations
                    </span>
                </div>

                <ul className="flex-1 space-y-0.5 px-2.5 py-4">
                    {SECTIONS.map(({ to, label, icon: Icon }) => {
                        const count = counts[to as keyof typeof counts];
                        const flagged = to === 'settings' && counts.settingsFlagged;
                        return (
                            <li key={to}>
                                <NavLink
                                    to={to}
                                    className={({ isActive }) =>
                                        cn(
                                            'group flex items-center gap-2.5 rounded px-2.5 py-2 text-sm transition-colors',
                                            'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--admin-signal))]',
                                            isActive
                                                ? 'bg-white/10 text-white'
                                                : 'text-slate-400 hover:bg-white/5 hover:text-slate-200',
                                        )
                                    }
                                >
                                    <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                                    <span className="flex-1">{label}</span>
                                    {typeof count === 'number' && (
                                        <span
                                            className={cn(
                                                'admin-mono text-[0.6875rem]',
                                                flagged
                                                    ? 'text-[hsl(var(--admin-signal))]'
                                                    : 'text-slate-500',
                                            )}
                                        >
                                            {count}
                                            {flagged && '•'}
                                        </span>
                                    )}
                                </NavLink>
                            </li>
                        );
                    })}
                </ul>

                <div className="border-t border-white/10 px-5 py-4">
                    <p className="admin-mono truncate text-[0.6875rem] text-slate-400">
                        {user?.email ?? user?.display_name ?? 'Signed in'}
                    </p>
                    <p className="admin-mono mt-0.5 text-[0.6875rem] text-slate-500">
                        {user?.role} · {user?.tier}
                    </p>
                    <Link
                        to="/library"
                        className="mt-3 inline-flex items-center gap-1.5 text-xs text-slate-400 transition-colors hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[hsl(var(--admin-signal))]"
                    >
                        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                        Back to library
                    </Link>
                </div>
            </nav>

            <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
                {/* Mobile section switcher — the rail collapses rather than
                    hiding navigation behind a menu button. */}
                <div className="flex gap-1 overflow-x-auto border-b border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-ink))] px-3 py-2 md:hidden">
                    {SECTIONS.map(({ to, label }) => (
                        <NavLink
                            key={to}
                            to={to}
                            className={({ isActive }) =>
                                cn(
                                    'whitespace-nowrap rounded px-2.5 py-1.5 text-xs transition-colors',
                                    isActive
                                        ? 'bg-white/10 text-white'
                                        : 'text-slate-400 hover:text-slate-200',
                                )
                            }
                        >
                            {label}
                        </NavLink>
                    ))}
                </div>

                <PostureStrip />

                <main className="min-h-0 flex-1 overflow-auto">
                    <div className="mx-auto max-w-[1400px] px-6 py-8 lg:px-10">
                        <Outlet />
                    </div>
                </main>
            </div>
        </div>
    );
}
