"""Linear queries used by startup orphan recovery."""

# RA-8753: by status NAME, never by type. In Review, In Progress and
# Pi-Dev: In Progress are all of type "started".
_IN_PROGRESS_QUERY = """
query InProgressPiCeoIssues($projectId: String!, $claimState: String!) {
    project(id: $projectId) {
        issues(filter: {
            state: { name: { eq: $claimState } }
        }, first: 30, orderBy: updatedAt) {
            nodes {
                id
                identifier
                title
                updatedAt
                state { name type }
                labels { nodes { name } }
                comments(first: 5, orderBy: createdAt) {
                    nodes { body createdAt }
                    pageInfo { hasNextPage endCursor }
                }
            }
        }
    }
}
"""

_RECOVERY_TARGET_QUERY = """
query RecoveryTargetPiCeoIssues($projectId: String!, $targetState: String!, $after: String) {
    project(id: $projectId) {
        issues(filter: {state: {name: {eq: $targetState}}},
               first: 30, after: $after, orderBy: updatedAt) {
            pageInfo { hasNextPage endCursor }
            nodes {
                id
                identifier
                state { name type }
                labels { nodes { name } }
                comments(first: 5, orderBy: createdAt) {
                    nodes { body createdAt }
                    pageInfo { hasNextPage endCursor }
                }
            }
        }
    }
}
"""

# RA-8753: read again immediately before the first recovery write.
_ISSUE_STATE_QUERY = """
query OrphanIssueState($issueId: String!) {
    issue(id: $issueId) {
        id
        state { name }
        comments(first: 50, orderBy: createdAt) {
            nodes { body createdAt }
        }
    }
}
"""

_COMMENT_PAGE_QUERY = """
query OrphanCommentPage($issueId: String!, $after: String) {
    issue(id: $issueId) {
        comments(first: 50, after: $after, orderBy: createdAt) {
            nodes { body createdAt }
            pageInfo { hasNextPage endCursor }
        }
    }
}
"""
