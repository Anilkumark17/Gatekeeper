# Task 3: Approval and Rejection Lifecycle Workflow

We need an explicit approval workflow for return requests with clear status transitions.

Key requirements:
- Return requests start in status `REQUESTED`.
- Allowed transitions:
  - `REQUESTED -> APPROVED`
  - `REQUESTED -> REJECTED`
- Once a return request is `REJECTED`, it cannot be approved or transitioned to any other state.
- Attempting invalid transitions must raise an explicit state transition error.
