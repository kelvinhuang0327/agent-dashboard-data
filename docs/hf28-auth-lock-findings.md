# HF28: packet lock replacement

## Finding: replacing a held lock permits concurrent writers

HF22A opens `.packet.lock` by pathname and locks the opened inode. An actor
with permission to alter the packet directory can unlink that pathname while a
writer holds the lock. The next writer creates and locks a different inode, so
both writers enter the critical section. Symlink rejection does not prevent this.

The `test_replacing_held_lock_must_not_allow_two_writers` regression pauses a
real writer after it loads the manifest under its lock, removes the lock path,
then starts a second writer for the same role and version. Before the fix both
writers succeeded and `verify` reported an unregistered artifact. This requires
directory mutation rights; it is not evidence of a bypass by an actor without
those rights.

The fix holds an exclusive lock on the packet root directory inode throughout
the critical section, in addition to the task-directory and lock-file locks.
This serializes fixed writers even if a task directory or its lock file is
replaced. The regressions verify that the second fixed writer waits, then
rejects the duplicate, and that `verify` finds no problems. Root locking also
serializes writes to different tasks under that root.

## Unresolved: old writers and a replaced lock

The original HF22A writer locks only `.packet.lock`; it does not acquire the
new root lock. With the lock file unchanged, a fixed writer and an old writer
serialize via the original lock. If an actor with directory write access replaces
that file, either version can bypass the other's lock. Both writers can succeed,
leaving an unregistered artifact. The two version-order tests are marked as
expected failures and reproduce the original lock protocol using the shared
packet helpers.

An updated writer cannot force already-running old code to acquire a new lock.
Stop old writers before relying on the new locking protocol, or use external
controls that prevent replacement of the lock and packet directory during any
mixed-version operation. This remains an unresolved compatibility limitation.

The root and its ancestors must be protected from replacement, and all writers
must use this root-lock protocol for its guarantee to apply. The lock is
advisory; programs that ignore it can still alter packet contents. Filesystems
must support exclusive `flock` on directories.
