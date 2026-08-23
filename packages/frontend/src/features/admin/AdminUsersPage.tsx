import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, Search } from 'lucide-react';
import { toast } from 'sonner';
import { format } from 'date-fns';
import {
    fetchAdminUsers,
    resetAdminUserQuota,
    updateAdminUser,
    type AdminUser,
} from '@/api/admin';
import { useAuthStore } from '@/stores/authStore';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import {
    Chip,
    Empty,
    ErrorNote,
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Td,
    Th,
    Tr,
} from './components/AdminPrimitives';

const PAGE_SIZE = 25;

export function AdminUsersPage() {
    const queryClient = useQueryClient();
    const me = useAuthStore((s) => s.user);
    const [query, setQuery] = useState('');
    const [search, setSearch] = useState('');
    const [offset, setOffset] = useState(0);

    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'users', { q: search, offset }],
        queryFn: () => fetchAdminUsers({ q: search, limit: PAGE_SIZE, offset }),
    });

    const mutationHandlers = {
        onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin'] }),
        onError: (err: Error) => toast.error(err.message),
    };

    const update = useMutation({
        mutationFn: ({ id, ...patch }: { id: string; role?: AdminUser['role']; tier?: AdminUser['tier'] }) =>
            updateAdminUser(id, patch),
        ...mutationHandlers,
        onSuccess: (user) => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            toast.success(`${user.email ?? 'User'} is now ${user.tier} · ${user.role}`);
        },
    });

    const resetQuota = useMutation({
        mutationFn: resetAdminUserQuota,
        ...mutationHandlers,
        onSuccess: (user) => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            toast.success(`Daily limits restored for ${user.email ?? 'user'}`);
        },
    });

    const users = data?.users ?? [];
    const total = data?.total ?? 0;

    return (
        <div className="space-y-6">
            <PageHead
                title="Users"
                lede="Tier is set by hand — there is no billing integration. Changing it takes effect at the user's next daily reset."
                count={total ? `${total} account${total === 1 ? '' : 's'}` : undefined}
                actions={
                    <form
                        className="relative"
                        onSubmit={(e) => {
                            e.preventDefault();
                            setSearch(query.trim());
                            setOffset(0);
                        }}
                    >
                        <Search
                            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[hsl(var(--admin-quiet))]"
                            aria-hidden="true"
                        />
                        <Input
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder="Search name or email"
                            aria-label="Search users by name or email"
                            className="h-8 w-56 pl-8 text-sm"
                        />
                    </form>
                }
            />

            {isError && <ErrorNote message="Couldn't load users." onRetry={refetch} />}
            {isPending && <LoadingRows rows={6} />}

            {!isPending && !isError && users.length === 0 && (
                <Empty>
                    {search
                        ? `Nothing matches “${search}”. Try part of an email address.`
                        : 'No accounts yet. Users appear here after their first sign-in.'}
                </Empty>
            )}

            {!isPending && !isError && users.length > 0 && (
                <Grid>
                    <table className="w-full border-collapse text-sm">
                        <GridHead>
                            <tr>
                                <Th>Account</Th>
                                <Th className="w-32">Tier</Th>
                                <Th className="w-32">Role</Th>
                                <Th className="w-32">Joined</Th>
                                <Th className="w-40">Daily limits</Th>
                            </tr>
                        </GridHead>
                        <tbody>
                            {users.map((user) => {
                                const isSelf = user.id === me?.id;
                                return (
                                    <Tr key={user.id}>
                                        <Td>
                                            <span className="block font-medium text-foreground">
                                                {user.display_name ?? 'Unnamed'}
                                                {isSelf && (
                                                    <Chip tone="muted" className="ml-2">
                                                        You
                                                    </Chip>
                                                )}
                                            </span>
                                            <Mono className="mt-0.5 block text-[hsl(var(--admin-quiet))]">
                                                {user.email ?? '—'}
                                            </Mono>
                                        </Td>
                                        <Td>
                                            <Select
                                                value={user.tier}
                                                onValueChange={(tier) =>
                                                    update.mutate({
                                                        id: user.id,
                                                        tier: tier as AdminUser['tier'],
                                                    })
                                                }
                                            >
                                                <SelectTrigger
                                                    className="h-8 text-xs"
                                                    aria-label={`Tier for ${user.email ?? user.display_name ?? 'user'}`}
                                                >
                                                    <SelectValue />
                                                </SelectTrigger>
                                                <SelectContent>
                                                    <SelectItem value="free">Free</SelectItem>
                                                    <SelectItem value="paid">Paid</SelectItem>
                                                </SelectContent>
                                            </Select>
                                        </Td>
                                        <Td>
                                            {/* Mirrors the server-side guard so the UI never
                                                offers an action the API will reject. */}
                                            <Select
                                                value={user.role}
                                                disabled={isSelf}
                                                onValueChange={(role) =>
                                                    update.mutate({
                                                        id: user.id,
                                                        role: role as AdminUser['role'],
                                                    })
                                                }
                                            >
                                                <SelectTrigger
                                                    className="h-8 text-xs"
                                                    aria-label={`Role for ${user.email ?? user.display_name ?? 'user'}`}
                                                    title={
                                                        isSelf
                                                            ? 'You can’t change your own role'
                                                            : undefined
                                                    }
                                                >
                                                    <SelectValue />
                                                </SelectTrigger>
                                                <SelectContent>
                                                    <SelectItem value="user">User</SelectItem>
                                                    <SelectItem value="admin">Admin</SelectItem>
                                                </SelectContent>
                                            </Select>
                                        </Td>
                                        <Td>
                                            <Mono className="text-[hsl(var(--admin-quiet))]">
                                                {user.created_at
                                                    ? format(new Date(user.created_at), 'yyyy-MM-dd')
                                                    : '—'}
                                            </Mono>
                                        </Td>
                                        <Td>
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                className="h-8 px-2 text-xs"
                                                disabled={resetQuota.isPending}
                                                onClick={() => resetQuota.mutate(user.id)}
                                            >
                                                <RotateCcw className="mr-1.5 h-3 w-3" aria-hidden="true" />
                                                Restore now
                                            </Button>
                                        </Td>
                                    </Tr>
                                );
                            })}
                        </tbody>
                    </table>
                </Grid>
            )}

            {total > PAGE_SIZE && (
                <div className="flex items-center justify-between">
                    <Mono className="text-[hsl(var(--admin-quiet))]">
                        {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
                    </Mono>
                    <div className="flex gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={offset === 0}
                            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                        >
                            Previous
                        </Button>
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={offset + PAGE_SIZE >= total}
                            onClick={() => setOffset(offset + PAGE_SIZE)}
                        >
                            Next
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
}
