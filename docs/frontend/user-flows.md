# Frontend user flows

The primary proposed flows are documented in [project user roles and primary journeys](../project/user-roles-and-primary-journeys.md).

The implemented MVP flow is: open the public query page → ask a question → receive a grounded answer (with inline `*bold*` text rendered cleanly and up to 2 suggested follow-up questions) or a calm error/empty-source state → optionally reply with `"1"`, `"Option 1"`, `"One"`, `"two"`, etc. using the same anonymous browser `session_id` to resolve and answer the matching suggested follow-up question.
