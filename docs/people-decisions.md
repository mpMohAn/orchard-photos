# Saved People corrections

People keeps its existing consent, detector, recognition model and matching thresholds.
After setup it still processes photos automatically while Orchard is open.

## Assignment provenance

The additive `face_decisions` table records new automatic assignments and explicit
confirmations from naming, assigning, merging or separating faces. Naming a group
confirms its current members; matching another group confirms the incoming members,
not previously automatic members of the destination. Later automatically attached
faces remain automatic. Older assignments retain their IDs and names and display
“Saved assignment”; migration does not invent a historical confirmation.

Exact saved-name search continues to use assigned, non-dismissed faces. Text in an
image or filename cannot establish a person's identity.

## Not sure

A deferred suggestion is not a negative match. `people_deferred` stores the target,
source and a fingerprint of their valid face membership, vectors, provenance and
model version. Reopening the app or adding an unrelated photo does not reintroduce
an unchanged suggestion. Relevant evidence changes make it eligible for the normal
suggestion checks again. “Different person” retains its separate exclusion behavior.

## Undo and transaction boundaries

Each manual correction and its row deltas commit in one SQLite transaction under
the People lock. A write reservation prevents another catalog writer from changing
the decision between validation and commit. Connection-local temporary triggers
capture only touched rows; they do not intercept background recognition connections.
Names, face assignments, provenance, exclusions and deferrals can be restored.
Vectors/crops are copied only for a dismissal that clears them, not for group moves.

The UI sends the latest command ID to Undo. Before any restoration, the transaction
checks every affected row and fingerprints the affected groups' membership, photo
existence, face boxes, embeddings and provenance. Changes to those groups cause an
atomic refusal with an explanation. Unrelated groups can continue processing.
Undo never resurrects a removed original photo. It is conservative: a new face in
an affected group can prevent Undo even if a human could reconcile the change.
There is no redo or arbitrary historical-edit interface.

The journal retains at most 20 manual corrections, 20 automatic groupings and 8 MiB of serialized payloads per
library. An individual larger correction is refused without changing the catalog;
use smaller groups. This bounds retained storage, not the existing recognition
pipeline's RAM or CPU. Restoring a dismissed detection requires retaining its crop
and vector temporarily in this local history. Clearing face data erases the journal,
provenance and deferrals too, with SQLite secure deletion enabled. Filesystem backups
and old rollback installations have their own retention.

## Delivery boundary

Generated-library tests cover old-schema migration, reopen/restart, exact search,
merge, split, dismissal restoration, rejection, deferral, stale IDs, changed evidence,
missing photos, atomic failure and retention. Browser workflows exercise persistent
Undo and Not sure through the real local API. These changes do not establish face
recognition accuracy or deliver the proposed app-wide resource coordinator, durable
stage scheduler, model-upgrade reconciliation or vector storage changes.

With background regrouping enabled, Undo additionally holds restored unnamed
groups against immediate automatic repetition. Confirmed unnamed faces, unchanged
Not sure decisions and explicit exclusions are protected during reconsideration.
See [background People grouping](background-people.md) for policy and limits.
