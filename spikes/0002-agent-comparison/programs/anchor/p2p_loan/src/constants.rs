//! Constants that clients need as well.

use anchor_lang::prelude::*;

/// First seed of every loan address; the borrower and the id follow.
#[constant]
pub const LOAN_SEED: &[u8] = b"loan";
