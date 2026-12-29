import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import {
    fetchFileCopyStatus,
    startFileCopy,
    stopFileCopy,
    type CopyReason,
    type FileCopyStatus,
} from '@/api/admin';
import { Button } from '@/components/ui/button';
import {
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

const KEY = ['admin', 'files'];

const REASONS: Record<CopyReason, string> = {
    login: 'The GitHub or Google login no longer works. The owner has to sign in again.',
    missing: 'The file is no longer in the repo or Drive.',
    changed: 'The file was changed after it was added, so it doesn’t match its checksum.',
    other: 'Something else went wrong. The worker’s log says what.',
};

export function AdminFilesPage() {
    const queryClient = useQueryClient();
    const { data, isPending, isError, refetch } = useQuery({
        queryKey: KEY,
        queryFn: fetchFileCopyStatus,
        refetchInterval: (query) => (query.state.data?.active ? 3000 : false),
    });

    const options = {
        onSuccess: (status: FileCopyStatus) => queryClient.setQueryData(KEY, status),
        onError: (err: Error) => toast.error(err.message),
    };
    const start = useMutation({ mutationFn: startFileCopy, ...options });
    const stop = useMutation({ mutationFn: stopFileCopy, ...options });
    const cannotStart = !data?.configured || data.remaining === 0 || start.isPending;

    return (
        <div className="space-y-6">
            <PageHead
                title="Files"
                lede="Copies papers from their owners’ GitHub repos and Google Drives into Paperstack’s own storage. The originals are only read and stay where they are. You can stop at any time and go on later."
                actions={
                    data?.active ? (
                        <Button
                            size="sm"
                            variant="outline"
                            disabled={stop.isPending}
                            onClick={() => stop.mutate()}
                        >
                            Stop
                        </Button>
                    ) : (
                        <div className="flex gap-2">
                            <Button
                                size="sm"
                                variant="outline"
                                disabled={cannotStart}
                                onClick={() => start.mutate('mine')}
                            >
                                Copy only mine
                            </Button>
                            <Button
                                size="sm"
                                disabled={cannotStart}
                                onClick={() => start.mutate('all')}
                            >
                                Copy everyone’s
                            </Button>
                        </div>
                    )
                }
            />

            {isError && <ErrorNote message="Couldn't load the file counts." onRetry={refetch} />}
            {isPending && <LoadingRows rows={3} />}

            {data && (
                <>
                    {!data.configured && (
                        <p className="max-w-2xl text-sm">
                            Paperstack’s own storage isn’t set up on this server yet. See “Paper
                            storage” in DEPLOYMENT.md.
                        </p>
                    )}
                    <Grid className="max-w-3xl">
                        <table className="w-full border-collapse text-sm">
                            <tbody>
                                <Count label="In Paperstack’s storage" value={data.stored} />
                                <Count label="Only in GitHub or Google Drive" value={data.remaining} />
                                <Count label="Being copied or waiting" value={data.active} />
                            </tbody>
                        </table>
                    </Grid>

                    {data.problems.length > 0 && (
                        <Grid className="max-w-3xl">
                            <table className="w-full border-collapse text-sm">
                                <GridHead>
                                    <tr>
                                        <Th>Couldn’t be copied last time</Th>
                                        <Th className="w-24">Papers</Th>
                                        <Th className="w-24">Users</Th>
                                    </tr>
                                </GridHead>
                                <tbody>
                                    {data.problems.map(({ reason, papers, users }) => (
                                        <Tr key={reason}>
                                            <Td>{REASONS[reason]}</Td>
                                            <Td>
                                                <Mono>{papers}</Mono>
                                            </Td>
                                            <Td>
                                                <Mono>{users}</Mono>
                                            </Td>
                                        </Tr>
                                    ))}
                                </tbody>
                            </table>
                        </Grid>
                    )}
                </>
            )}
        </div>
    );
}

function Count({ label, value }: { label: string; value: number }) {
    return (
        <Tr>
            <Th>{label}</Th>
            <Td className="w-32">
                <Mono>{value}</Mono>
            </Td>
        </Tr>
    );
}
