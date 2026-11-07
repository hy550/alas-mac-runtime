//! Launcher and watchdog for ALAS on this Mac.
//!
//! The contract with the Python side is unchanged (see MAC-SETUP.md):
//! `.local/alas-background.lock` (flock), `.local/alas-background.json`
//! (`{"pid": .., "created": ..}` with psutil's create_time), `config/runningalas`
//! and `config/reloadalas`, `.local/alas-env.json`, and HTTP 200 on port 22267.

pub mod carry;
pub mod env;
pub mod launcher;
pub mod layout;
pub mod lock;
pub mod pidfile;
pub mod policy;
pub mod procinfo;
pub mod supervise;
