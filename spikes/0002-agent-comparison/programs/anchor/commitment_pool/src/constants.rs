//! Constants of the program.
use anchor_lang::prelude::*;

/// First seed of every pool address.
#[constant]
pub const POOL_SEED: &[u8] = b"pool";

/// First seed of every member address.
#[constant]
pub const MEMBER_SEED: &[u8] = b"member";

/// A member who leaves early pays one part in this many of the deposit, rounded up (10 %).
#[constant]
pub const PENALTY_DIVISOR: u64 = 10;
