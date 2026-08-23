import { Navigate, useParams } from 'react-router-dom';

/**
 * The overview used to be its own page at `/library/collection/:id/overview`.
 * It is now a tab on the collection workspace, so old links and bookmarks land
 * on that tab instead of 404ing.
 */
export function CollectionOverviewRedirect() {
    const { collectionId } = useParams<{ collectionId: string }>();
    return <Navigate to={`/library/collection/${collectionId}?tab=overview`} replace />;
}
