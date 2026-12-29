import { createBrowserRouter, Navigate } from 'react-router-dom'
import { OAuthCallbackPage } from '@/features/auth/OAuthCallbackPage'
import { ProtectedLayout } from '@/layouts/ProtectedLayout'
import { AppLayout } from '@/layouts/AppLayout'
import { CollectionOverviewRedirect } from '@/features/collections/CollectionOverviewRedirect'

export const router = createBrowserRouter(
    [
        {
            // Lazy to keep the login screen and its typeface CSS out of the
            // main bundle; the font files themselves were always fetched
            // on-use, not on-import.
            path: '/login',
            lazy: () =>
                import('@/features/auth/LoginPage').then((m) => ({
                    Component: m.LoginPage,
                })),
        },
        { path: '/auth/callback', element: <OAuthCallbackPage /> },
        {
            path: '/',
            element: <ProtectedLayout />,
            children: [
                {
                    // Outside AppLayout: the signup screen has no sidebar and
                    // no app chrome. Inside ProtectedLayout, so it still
                    // requires a token.
                    path: 'welcome',
                    lazy: () =>
                        import('@/features/signup/ProfileSetupPage').then((m) => ({
                            Component: m.ProfileSetupPage,
                        })),
                },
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
                                import('@/features/collections/CollectionWorkspace').then((m) => ({
                                    Component: m.CollectionWorkspace,
                                })),
                        },
                        {
                            path: 'library/collection/:collectionId/overview',
                            element: <CollectionOverviewRedirect />,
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
                        { index: true, element: <Navigate to="/admin/dashboard" replace /> },
                        {
                            path: 'dashboard',
                            lazy: () =>
                                import('@/features/admin/AdminDashboardPage').then((m) => ({
                                    Component: m.AdminDashboardPage,
                                })),
                        },
                        {
                            path: 'dashboard/feature/:feature',
                            lazy: () =>
                                import('@/features/admin/AdminFeatureDetailPage').then((m) => ({
                                    Component: m.AdminFeatureDetailPage,
                                })),
                        },
                        {
                            // Splat, not :model — OpenRouter ids contain
                            // slashes (`openai/gpt-4o`).
                            path: 'dashboard/model/:provider/*',
                            lazy: () =>
                                import('@/features/admin/AdminModelDetailPage').then((m) => ({
                                    Component: m.AdminModelDetailPage,
                                })),
                        },
                        {
                            path: 'dashboard/user/:userId',
                            lazy: () =>
                                import('@/features/admin/AdminUserDetailPage').then((m) => ({
                                    Component: m.AdminUserDetailPage,
                                })),
                        },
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
                            path: 'files',
                            lazy: () =>
                                import('@/features/admin/AdminFilesPage').then((m) => ({
                                    Component: m.AdminFilesPage,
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
    ],
)
