//! Constants of the program.
use anchor_lang::prelude::*;

/// First seed of every `Migration` account.
#[constant]
pub const MIGRATION_SEED: &[u8] = b"migration";
