import { createBrowserRouter, Navigate } from 'react-router-dom'
import { LoginPage } from '@/features/auth/LoginPage'
import { OAuthCallbackPage } from '@/features/auth/OAuthCallbackPage'
import { ProtectedLayout } from '@/layouts/ProtectedLayout'
import { AppLayout } from '@/layouts/AppLayout'

export const router = createBrowserRouter(
    [
        { path: '/login', element: <LoginPage /> },
        { path: '/auth/callback', element: <OAuthCallbackPage /> },
        {
            path: '/',
            element: <ProtectedLayout />,
            children: [
                {
                    element: <AppLayout />,
                    children: [
                        { index: true, element: <Navigate to="/library" replace /> },
                        {
                            path: 'library',
                            lazy: () =>
                                import('@/features/library/LibraryPage').then((m) => ({
                                    Component: m.LibraryPage,
                                })),
                        },
                        {
                            path: 'library/collection/:collectionId',
                            lazy: () =>
                                import('@/features/library/LibraryPage').then((m) => ({
                                    Component: m.LibraryPage,
                                })),
                        },
                        {
                            path: 'library/collection/:collectionId/overview',
                            lazy: () =>
                                import('@/features/collections/CollectionDetailPage').then((m) => ({
                                    Component: m.CollectionDetailPage,
                                })),
                        },
                        {
                            path: 'library/tag/:tagId',
                            lazy: () =>
                                import('@/features/library/LibraryPage').then((m) => ({
                                    Component: m.LibraryPage,
                                })),
                        },
                        {
                            path: 'chat/collection/:collectionId',
                            lazy: () =>
                                import('@/features/chat/CollectionChatPage').then((m) => ({
                                    Component: m.CollectionChatPage,
                                })),
                        },
                    ],
                },
                {
                    path: 'viewer/:pdfId',
                    lazy: () =>
                        import('@/features/viewer/ViewerPage').then((m) => ({
                            Component: m.ViewerPage,
                        })),
                },
                {
                    // Lazy throughout, so the console never ships in the
                    // bundle of a reader who can't open it.
                    path: 'admin',
                    lazy: () =>
                        import('@/layouts/AdminLayout').then((m) => ({
                            Component: m.AdminLayout,
                        })),
                    children: [
                        { index: true, element: <Navigate to="/admin/models" replace /> },
                        {
                            path: 'models',
                            lazy: () =>
                                import('@/features/admin/AdminModelsPage').then((m) => ({
                                    Component: m.AdminModelsPage,
                                })),
                        },
                        {
                            path: 'tiers',
                            lazy: () =>
                                import('@/features/admin/AdminTiersPage').then((m) => ({
                                    Component: m.AdminTiersPage,
                                })),
                        },
                        {
                            path: 'users',
                            lazy: () =>
                                import('@/features/admin/AdminUsersPage').then((m) => ({
                                    Component: m.AdminUsersPage,
                                })),
                        },
                        {
                            path: 'settings',
                            lazy: () =>
                                import('@/features/admin/AdminSettingsPage').then((m) => ({
                                    Component: m.AdminSettingsPage,
                                })),
                        },
                        {
                            path: 'audit',
                            lazy: () =>
                                import('@/features/admin/AdminAuditPage').then((m) => ({
                                    Component: m.AdminAuditPage,
                                })),
                        },
                    ],
                },
            ],
        },
        {
            path: '/shared/:token',
            lazy: () =>
                import('@/features/sharing/SharedViewerPage').then((m) => ({
                    Component: m.SharedViewerPage,
                })),
        },
    ],
)
