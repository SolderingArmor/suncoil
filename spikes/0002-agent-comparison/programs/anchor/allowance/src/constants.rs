//! Seeds and sizes.

use anchor_lang::prelude::*;

/// First seed of a `Treasury`.
#[constant]
pub const TREASURY_SEED: &[u8] = b"treasury";

/// First seed of a `Spender`.
#[constant]
pub const SPENDER_SEED: &[u8] = b"spender";

/// Length of a day in seconds.
#[constant]
pub const SECONDS_PER_DAY: i64 = 86_400;

/// Records of removed spenders that a new treasury has room for. It grows when more are needed.
pub const INITIAL_REMOVED_RECORDS: usize = 4;
