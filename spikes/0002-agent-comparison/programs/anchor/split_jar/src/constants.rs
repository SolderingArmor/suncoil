//! Constants that clients need too.

use anchor_lang::prelude::*;

/// First seed of every jar address.
#[constant]
pub const JAR_SEED: &[u8] = b"jar";

/// The whole of a tip, in basis points.
#[constant]
pub const MAX_BPS: u16 = 10_000;
